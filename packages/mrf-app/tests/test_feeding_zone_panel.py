"""The feeding-zone panel and the "Find hot spots" action of the main window (needs Qt)."""

from __future__ import annotations

import re
import sys
import time
from collections.abc import Callable, Iterator
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

import numpy as np
import pytest

from mrfoundry.analysis.distance_analysis import ANALYSIS_VERSION
from mrfoundry.analysis.feeding import deficit_error_mm
from mrfoundry.analysis.modulus import (
    MODULUS_REFERENCE_VOLUME_QUANTITY,
    MODULUS_UNATTRIBUTED_SURFACE_QUANTITY,
    MODULUS_VOLUME_COUNTED_QUANTITIES,
    MODULUS_VOLUME_DEVIATION_QUANTITY,
    MODULUS_VOLUME_SAMPLED_QUANTITY,
)
from mrfoundry.app.analysis_resolution import AnalysisResolution
from mrfoundry.app.feeding_zone_rows import length_mm_text, position_mm_texts
from mrfoundry.core.validity import RuleWarning, WarningCode
from mrfoundry.geometry import SurfaceMesh, t0
from mrfoundry.mesh import VolumeFallback, VolumeMethod
from mrfoundry.mesh.surface_attribution import SURFACE_BODIES_QUANTITY
from mrfoundry.project import ProvenanceStep
from mrfoundry.workflow import (
    STAGE_HOT_SPOTS,
    STAGE_ZONE_MODULI,
    analyze_casting_model,
    analyze_hot_spots,
)
from mrfoundry.workflow.hot_spots import ZONE_REFERENCE_VOLUME_QUANTITY

if TYPE_CHECKING:
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication

    from mrfoundry.analysis.hot_spot_convergence import HotSpotConvergence
    from mrfoundry.app.feeding_zone_panel import FeedingZonePanel
    from mrfoundry.app.main_window import MainWindow
    from mrfoundry.project import AnalysisWarning

pytestmark = [pytest.mark.gui, pytest.mark.usefixtures("child_jobs_in_thread")]

_WAIT_TIMEOUT_S = 120.0
_SPACING_MM = 5.0
_DUMBBELL_BOXES = (
    ((0.0, 0.0, 0.0), (0.06, 0.06, 0.06)),
    ((0.06, 0.02, 0.02), (0.12, 0.04, 0.04)),
    ((0.12, 0.0, 0.0), (0.16, 0.04, 0.04)),
)
"""Two cubes (60 mm and 40 mm) joined by a 20 mm bar: two zones, one neck."""
_ZONE_COLUMNS = 11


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
def window(
    qapp: QApplication,
    tmp_path: Path,
    dispose_window: Callable[[QApplication, MainWindow], None],
) -> Iterator[MainWindow]:
    from PySide6.QtCore import QSettings

    from mrfoundry.app.main import create_main_window

    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    main_window = create_main_window(qapp, settings, language="en")
    if sys.platform != "win32":
        main_window.show()
    qapp.processEvents()
    yield main_window
    # Deleting a window whose background job still runs aborts the process (a test that
    # failed mid-job): let the job end first.
    _wait_idle(main_window)
    main_window.set_language("en")
    dispose_window(qapp, main_window)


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


@pytest.mark.real_child_process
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


def test_the_frame_is_one_more_actor_and_survives_a_language_change(analyzed: MainWindow) -> None:
    _find(analyzed)
    panel = _panel(analyzed)
    markers = analyzed.zone_markers
    plotter = analyzed.plotter
    assert markers is not None
    assert plotter is not None
    actors = set(plotter.renderer.actors.values())

    panel.select_zone(2)
    added = set(plotter.renderer.actors.values()) - actors
    assert len(added) == 1
    assert markers.chosen_zone == 2
    assert actors < set(plotter.renderer.actors.values())  # the other numbers stay

    panel.select_zone(0)
    assert markers.chosen_zone is None
    assert set(plotter.renderer.actors.values()) == actors

    panel.select_zone(2)
    analyzed.set_language("pl")
    assert panel.selected_zone == markers.chosen_zone == 2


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

    def fail(*_args: object, **_options: object) -> None:
        raise ValueError("the mesh is not the mesh of the field")

    monkeypatch.setattr("mrfoundry.app.child_jobs.analyze_hot_spots", fail)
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
        "mrfoundry.app.main_window_zones.hot_spot_step_cost",
        lambda _count, *, cells, in_child_process: hot_spot_step_cost(
            20_000_000, cells=20_500_000, in_child_process=in_child_process
        ),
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
    assert text.startswith(
        "The grid is large: it has 20,000,000 voxels in the metal and 20,500,000 cells in the "
        "box around the solid. Finding hot spots took about 2.9 to 35.9 s on the measurement "
        "computer for grids large enough for this question. The longest time comes from a shape "
        "with very many triangles: a model with many triangles takes longer. "
    )
    assert "GiB, from the cells of the box and the voxels in the metal." in text
    assert "overestimates" not in text
    assert "about 1.2 GiB" in text  # 164 MiB + 20.5e6 cells x 36 B + 20e6 voxels x 19 B
    assert "measured only on a plain block" in text  # 2e7: only the block was measured
    assert "extrapolation" not in text
    assert "one computer only" in text
    assert "a slower computer takes longer" in text
    assert _panel(analyzed).analysis is None


@pytest.mark.parametrize(
    ("voxels", "block_only", "extrapolation"),
    [
        (500_000, False, True),  # below 1 004 897: outside every measurement
        (6_000_000, False, False),  # inside 1e6 to 1e7: neither sentence
        (20_000_000, True, False),  # above 10 022 951: only the block was measured
        (40_000_000, False, True),  # above 30 163 104: outside every measurement
    ],
)
def test_the_cost_text_names_the_basis_of_the_figures(
    analyzed: MainWindow, voxels: int, block_only: bool, extrapolation: bool
) -> None:
    from mrfoundry.app.hot_spot_cost import hot_spot_step_cost

    text = _panel(analyzed).cost_warning_text(hot_spot_step_cost(voxels, cells=voxels))
    assert ("measured only on a plain block" in text) is block_only
    assert ("extrapolation" in text) is extrapolation


@pytest.mark.parametrize(
    ("voxels", "block_only", "extrapolation"),
    [
        (50_000, False, True),  # below 126 440 at h: outside every measurement
        (800_000, False, False),  # inside the range every shape was measured in
        (2_000_000, True, False),  # above 1 009 714: only the block was measured
        (4_000_000, False, True),  # above 3 000 000: outside every measurement
    ],
)
def test_the_convergence_cost_text_names_the_basis_of_the_figures_too(
    analyzed: MainWindow, voxels: int, block_only: bool, extrapolation: bool
) -> None:
    from mrfoundry.app.hot_spot_cost import convergence_check_cost

    text = _panel(analyzed).convergence_cost_text(convergence_check_cost(voxels, cells_at_h=voxels))
    assert ("measured only on a plain block" in text) is block_only
    assert ("extrapolation" in text) is extrapolation
    assert "Finding hot spots took" not in text  # the figures are those of the whole check


@pytest.mark.parametrize(
    ("voxels", "cells", "english", "polish"),
    [
        (
            5_000_000,
            19_999_999,
            "The grid is large: it has 5,000,000 voxels in the metal. ",
            "Siatka jest duża: liczba wokseli w metalu wynosi 5 000 000. ",
        ),
        (  # the thin turned housing of issue #2619
            1_574_253,
            42_427_212,
            "The grid is large: the box around the solid has 42,427,212 cells, 1,574,253 of them "
            "in the metal. ",
            "Siatka jest duża: liczba komórek prostopadłościanu wokół bryły wynosi 42 427 212, "
            "z czego 1 574 253 w metalu. ",
        ),
        (
            5_000_000,
            20_000_000,
            "The grid is large: it has 5,000,000 voxels in the metal and 20,000,000 cells in the "
            "box around the solid. ",
            "Siatka jest duża: liczba wokseli w metalu wynosi 5 000 000, a liczba komórek "
            "prostopadłościanu wokół bryły 20 000 000. ",
        ),
    ],
    ids=["metal", "box", "both"],
)
def test_the_step_question_names_the_size_that_caused_it(
    analyzed: MainWindow, voxels: int, cells: int, english: str, polish: str
) -> None:
    from mrfoundry.app.hot_spot_cost import hot_spot_step_cost

    cost = hot_spot_step_cost(voxels, cells=cells)
    assert cost.warn
    for language, start in (("en", english), ("pl", polish)):
        analyzed.set_language(language)
        text = _panel(analyzed).cost_warning_text(cost)
        assert text.replace("\u00a0", " ").startswith(start)


@pytest.mark.parametrize(
    ("voxels", "cells", "english", "polish"),
    [
        (
            625_000,
            2_499_999,
            "At h/2 the solid has about 5,000,000 voxels: 625,000 at h times 8, the cube of ",
            "Przy h/2 liczba wokseli bryły wynosi około 5 000 000: 625 000 przy h razy 8, ",
        ),
        (
            126_440,
            3_486_000,
            "At h/2 the box around the solid has about 27,888,000 cells: 3,486,000 at h times 8, ",
            "Przy h/2 liczba komórek prostopadłościanu wokół bryły wynosi około 27 888 000: "
            "3 486 000 przy h razy 8, ",
        ),
        (
            625_000,
            2_500_000,
            "At h/2 the solid has about 5,000,000 voxels and the box around it about 20,000,000 "
            "cells: 8 times as many as at h, ",
            "Przy h/2 liczba wokseli bryły wynosi około 5 000 000, a liczba komórek "
            "prostopadłościanu wokół niej około 20 000 000: 8 razy więcej niż przy h, ",
        ),
    ],
    ids=["metal", "box", "both"],
)
def test_the_convergence_question_names_the_size_that_caused_it(
    analyzed: MainWindow, voxels: int, cells: int, english: str, polish: str
) -> None:
    from mrfoundry.app.hot_spot_cost import convergence_check_cost

    cost = convergence_check_cost(voxels, cells_at_h=cells)
    assert cost.warn
    for language, start in (("en", english), ("pl", polish)):
        analyzed.set_language(language)
        text = _panel(analyzed).convergence_cost_text(cost)
        assert text.replace("\u00a0", " ").startswith(start)


def test_a_box_above_the_measured_ones_is_an_extrapolation_of_the_grid(
    analyzed: MainWindow,
) -> None:
    from mrfoundry.app.hot_spot_cost import hot_spot_step_cost

    # The metal is within the measured sizes, only the box is not.
    text = _panel(analyzed).cost_warning_text(hot_spot_step_cost(3_006_773, cells=80_760_967))
    assert "The grid is outside the measured sizes, so these figures are an extrapolation." in text


def test_both_questions_ask_last_and_do_not_say_that_a_cancel_is_impossible(
    analyzed: MainWindow,
) -> None:
    from mrfoundry.app.hot_spot_cost import convergence_check_cost, hot_spot_step_cost

    panel = _panel(analyzed)
    for language, end, forbidden in (
        ("en", "Continue?", "cancel"),
        ("pl", "Kontynuować?", "anulow"),
    ):
        analyzed.set_language(language)
        for text in (
            panel.cost_warning_text(hot_spot_step_cost(6_000_000, cells=6_000_000)),
            panel.convergence_cost_text(convergence_check_cost(800_000, cells_at_h=800_000)),
        ):
            assert text.endswith(end)
            assert forbidden not in text


def test_the_step_hands_over_the_voxels_in_the_metal_and_the_cells_of_the_box(
    analyzed: MainWindow, monkeypatch: pytest.MonkeyPatch
) -> None:
    from mrfoundry.app.hot_spot_cost import hot_spot_step_cost

    counts: list[tuple[int, int, bool]] = []

    def small_cost(count: int, *, cells: int, in_child_process: bool) -> object:
        counts.append((count, cells, in_child_process))
        return hot_spot_step_cost(count, cells=cells)

    monkeypatch.setattr("mrfoundry.app.main_window_zones.hot_spot_step_cost", small_cost)
    _find(analyzed)
    shown = analyzed.shown_analysis
    assert shown is not None
    # The step runs in a child process, whose memory counts too (issue #2892).
    assert counts == [(shown.inside_count, shown.field.grid.mask.size, True)]
    assert shown.field.grid.mask.size > shown.inside_count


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


# -- convergence at h/2 and feeding routes (on demand) ---------------------------------


def _wait_for_job(window: MainWindow, started: bool) -> None:
    assert started
    _wait_idle(window)


def test_extra_stage_texts_exist(window: MainWindow) -> None:
    from mrfoundry.app.feeding_zone_extras_job import (
        STAGE_FEEDING_ROUTES,
        STAGE_HOT_SPOT_CONVERGENCE,
    )

    generic = window.stage_text("no such stage")
    assert window.stage_text(STAGE_HOT_SPOT_CONVERGENCE) != generic
    assert window.stage_text(STAGE_FEEDING_ROUTES) != generic


def test_buttons_follow_the_zones_the_selection_and_the_job(analyzed: MainWindow) -> None:
    panel = _panel(analyzed)
    assert not panel.convergence_button.isEnabled()
    assert not panel.routes_button.isEnabled()
    assert not analyzed.check_hot_spot_convergence()  # no zones yet
    _find(analyzed)
    assert panel.convergence_button.isEnabled()
    assert panel.selected_zones == ()
    assert not panel.routes_button.isEnabled()  # no riser zone chosen, no default
    assert not analyzed.find_feeding_routes()
    panel.select_zone(1)
    assert panel.routes_button.isEnabled()
    assert analyzed.check_hot_spot_convergence()
    assert not panel.convergence_button.isEnabled()  # a job runs
    assert not panel.routes_button.isEnabled()
    assert not analyzed.find_feeding_routes()  # one job at a time
    _wait_idle(analyzed)
    assert panel.convergence_button.isEnabled()
    assert panel.routes_button.isEnabled()


@pytest.mark.real_child_process
def test_convergence_of_the_dumbbell_shows_its_result_in_the_panel(
    analyzed: MainWindow,
) -> None:
    from mrfoundry.core.validity import RuleWarning, WarningCode

    _find(analyzed)
    panel = _panel(analyzed)
    _wait_for_job(analyzed, analyzed.check_hot_spot_convergence())
    result = panel.convergence
    assert result is not None
    comparison = result.comparison
    assert (comparison.coarse_count, comparison.fine_count) == (2, 2)
    assert comparison.agrees
    text = panel.convergence_label.text()
    assert panel.convergence_label.isVisibleTo(panel)
    assert "Voxel spacing h: 5 mm, h/2: 2.5 mm" in text
    assert "Hot spots at h: 2, at h/2: 2. Matched pairs: 2." in text
    assert "Result: every hot spot has a counterpart" in text
    # the offset and its limit say why the position counts as converged (mm, like the shift)
    offset_m = max(m.offset_m for m in comparison.matches)
    limit_m = max(m.offset_limit_m for m in comparison.matches)
    assert offset_m <= limit_m
    assert f"position region at h/2: {length_mm_text(offset_m)} mm" in text
    assert f"limit: {length_mm_text(limit_m)} mm." in text
    assert "the offset is within its limit" in text
    assert "Not stored in the project" in text
    assert "No warnings." in text
    assert "not confirmed" not in text
    # a warning of the grid at h/2 makes the agreement doubtful, one at h is only counted (#2208)
    warning = RuleWarning(
        code=WarningCode.OUT_OF_RANGE,
        quantity="hot_spot_unresolved_prominence",
        value=0.0025,
        message="raw",
    )
    doubtful = replace(comparison, fine=replace(comparison.fine, warnings=(warning,)))
    panel.set_convergence(replace(result, comparison=doubtful))
    text = panel.convergence_label.text()
    assert "Result: no difference found, but not confirmed, because the check has" in text
    assert "converged" not in text
    coarse = replace(comparison, coarse=replace(comparison.coarse, warnings=(warning,)))
    panel.set_convergence(replace(result, comparison=coarse))
    text = panel.convergence_label.text()
    assert "its position converged" in text
    assert "The grid at h has warnings: 1." in text


def test_a_warning_about_the_estimate_alone_is_listed_for_one_grid(window: MainWindow) -> None:
    # Issue #3248: a block with a slot, so that 10 mm of metal are left below it. The command lists
    # the same (test_cli_hot_spots.py).
    slotted = (
        ((0.0, 0.0, 0.0), (0.1, 0.06, 0.01)),
        ((0.0, 0.0, 0.01), (0.047, 0.06, 0.04)),
        ((0.053, 0.0, 0.01), (0.1, 0.06, 0.04)),
    )

    def lines(spacing_mm: float) -> tuple[list[str], list[str]]:
        panel = _zones_of(window, slotted, spacing_mm)
        _wait_for_job(window, window.check_hot_spot_convergence())
        text = panel.convergence_text().splitlines()
        return (
            [line for line in text if "The metal is only about 10 mm thick at" in line],
            [line for line in text if line.startswith("The grid at h has warnings")],
        )

    (place,), counted = lines(2.0)
    assert "Grid at h:" in place
    assert "nothing has to be done for the grid" in place
    assert counted == []

    (coarse, fine), counted = lines(4.0)
    assert "Grid at h:" in coarse
    assert "If that place matters, give its thickness" in coarse
    assert "Grid at h/2:" in fine
    assert "nothing has to be done for the grid" in fine
    assert counted == ["The grid at h has warnings: 2."]


_GAP_BOXES = (((0.0, 0.0, 0.0), (0.04, 0.04, 0.04)), ((0.0403, 0.0, 0.0), (0.0803, 0.04, 0.04)))
"""Issue #2950: two separate cubes of 40 mm, 0.3 mm apart."""


def _check_of_the_gap(window: MainWindow, spacing_mm: float) -> tuple[FeedingZonePanel, Any]:
    panel = _zones_of(window, _GAP_BOXES, spacing_mm)
    _wait_for_job(window, window.check_hot_spot_convergence())
    assert panel.convergence is not None
    return panel, panel.convergence


def test_the_finer_spacing_is_not_advised_when_it_joins_two_bodies(window: MainWindow) -> None:
    panel, result = _check_of_the_gap(window, 2.8)
    assert (result.comparison.coarse_count, result.comparison.fine_count) == (2, 1)
    lines = panel.convergence_text().splitlines()
    verdict = lines.index("Result: the hot spots depend on the grid.")
    assert lines[verdict + 1] == (
        "The grid at h/2 joins separate bodies that have a gap between them in the model, so this "
        "result is about the joined shape. Close the gap in CAD or resolve it with the voxel grid: "
        "see the warning about the bodies."
    )
    text = "\n".join(lines)
    assert "The number of hot spots changes when the voxel spacing is halved" in text
    assert "has no counterpart at the other; the hot spots depend on the grid." in text
    assert "finer voxel spacing" not in text
    window.set_language("pl")
    text = panel.convergence_text()
    assert "\nSiatka przy h/2 łączy oddzielne bryły, między którymi w modelu jest szczelina" in text
    assert "Liczba gorących węzłów zmienia się" in text
    assert "Użyj mniejszego rozmiaru woksela" not in text


def test_an_agreement_on_joined_bodies_says_so_next_to_the_result(window: MainWindow) -> None:
    panel, result = _check_of_the_gap(window, 1.4)
    assert (result.comparison.coarse_count, result.comparison.fine_count) == (1, 1)
    lines = panel.convergence_text().splitlines()
    (verdict,) = (i for i, line in enumerate(lines) if line.startswith("Result: "))
    assert lines[verdict].startswith("Result: no difference found, but not confirmed")
    assert lines[verdict + 1].startswith(
        "Both grids join separate bodies that have a gap between them in the model, so this result "
        "is about the joined shape."
    )
    assert "converged" not in panel.convergence_text()
    window.set_language("pl")
    text = panel.convergence_text()
    assert "\nWynik: nie znaleziono różnicy, ale nie jest to potwierdzone" in text
    assert "\nObie siatki łączą oddzielne bryły, między którymi w modelu jest szczelina" in text
    window.set_language("en")
    # Joined at h only: the result is confirmed, and the note stands next to it all the same.
    fine = replace(
        result.study.fine, warnings=(), generated=replace(result.study.fine.generated, warnings=())
    )
    panel.set_convergence(replace(result, study=replace(result.study, fine=fine)))
    lines = panel.convergence_text().splitlines()
    (verdict,) = (i for i, line in enumerate(lines) if line.startswith("Result: "))
    assert "its position converged" in lines[verdict]
    assert lines[verdict + 1].startswith("The grid at h joins separate bodies")


def test_bodies_that_both_grids_keep_apart_leave_the_result_alone(window: MainWindow) -> None:
    boxes = (((0.0, 0.0, 0.0), (0.04, 0.04, 0.04)), ((0.0, 0.0, 0.045), (0.04, 0.04, 0.085)))
    panel = _zones_of(window, boxes, 4.0)
    _wait_for_job(window, window.check_hot_spot_convergence())
    text = panel.convergence_text()
    assert "Separate bodies of the casting model nearly touch" in text
    assert "about the joined shape" not in text


def test_routes_for_riser_zone_1_fill_the_route_table(analyzed: MainWindow) -> None:
    _find(analyzed)
    panel = _panel(analyzed)
    panel.select_zone(1)
    assert panel.selected_zones == (1,)
    _wait_for_job(analyzed, analyzed.find_feeding_routes())
    result = panel.routes
    assert result is not None
    assert result.riser_zones == (1,)
    assert len(result.routes) == 1
    assert panel.route_table.rowCount() == len(result.routes)
    route = result.routes[0]
    assert route.zone == 2
    assert route.riser_zone == 1
    cells = [panel.route_table.item(0, column) for column in range(3)]
    assert [cell.text() for cell in cells if cell is not None] == ["2", "1", "2 → 1"]
    assert "riser zones 1 " in panel.routes_label.text()
    assert "Not stored in the project" in panel.routes_label.text()
    # every fed zone without its own riser is an isolated hot spot (feeding.py docstring)
    assert "isolated hot spot" in panel.routes_warnings_label.text()


def test_several_riser_zones_can_be_chosen(analyzed: MainWindow) -> None:
    from PySide6.QtCore import QItemSelectionModel

    _find(analyzed)
    panel = _panel(analyzed)
    model = panel.zone_table.selectionModel()
    flags = QItemSelectionModel.SelectionFlag.Select | QItemSelectionModel.SelectionFlag.Rows
    for row in range(panel.zone_table.rowCount()):
        model.select(panel.zone_table.model().index(row, 0), flags)
    assert panel.selected_zones == (1, 2)
    _wait_for_job(analyzed, analyzed.find_feeding_routes())
    result = panel.routes
    assert result is not None
    assert result.routes == ()
    assert "Every zone carries a riser" in panel.routes_label.text()
    assert panel.route_table.isHidden()


def test_new_zones_or_a_new_analysis_drop_the_extra_results(analyzed: MainWindow) -> None:
    _find(analyzed)
    panel = _panel(analyzed)
    panel.select_zone(1)
    _wait_for_job(analyzed, analyzed.find_feeding_routes())
    assert panel.routes is not None
    _find(analyzed)  # the zones are found again: the routes belong to the old ones
    assert panel.routes is None
    assert panel.route_table.rowCount() == 0
    _wait_for_job(analyzed, analyzed.check_hot_spot_convergence())
    assert panel.convergence is not None
    assert analyzed.start_analysis(AnalysisResolution(spacing_mm=_SPACING_MM))
    _wait_idle(analyzed)
    assert panel.convergence is None
    assert panel.routes is None


def test_a_result_for_other_zones_is_dropped(analyzed: MainWindow) -> None:
    _find(analyzed)
    panel = _panel(analyzed)
    zones = panel.analysis
    assert zones is not None
    panel.select_zone(1)
    assert analyzed.find_feeding_routes()
    panel.set_analysis(None)  # the zones change while the job runs
    _wait_idle(analyzed)
    assert panel.routes is None
    panel.set_analysis(zones)
    panel.select_zone(1)
    assert analyzed.find_feeding_routes()
    _wait_idle(analyzed)
    assert panel.routes is not None  # the same zones: kept


def test_a_large_convergence_check_asks_first_with_the_measured_cost_of_the_check(
    analyzed: MainWindow, monkeypatch: pytest.MonkeyPatch
) -> None:
    from PySide6.QtWidgets import QMessageBox

    from mrfoundry.app.hot_spot_cost import convergence_check_cost

    _find(analyzed)
    shown = analyzed.shown_analysis
    assert shown is not None
    counts: list[tuple[int, int]] = []

    def large_cost(count: int, *, cells_at_h: int, in_child_process: bool) -> object:
        counts.append((count, cells_at_h))
        return convergence_check_cost(
            1_000_000, cells_at_h=4_000_000, in_child_process=in_child_process
        )

    monkeypatch.setattr("mrfoundry.app.main_window_zones.convergence_check_cost", large_cost)
    asked: list[tuple[str, str]] = []

    def decline(_parent: object, title: str, text: str, *_rest: object) -> object:
        asked.append((title, text))
        return QMessageBox.StandardButton.No

    monkeypatch.setattr(QMessageBox, "question", decline)
    assert not analyzed.check_hot_spot_convergence()
    assert not analyzed.is_busy
    # The counts at h, not the estimate at h/2, and the cells of the whole box.
    assert counts == [(shown.inside_count, shown.field.grid.mask.size)]
    assert len(asked) == 1
    title, text = asked[0]
    assert title == "Check convergence (h/2)"
    assert text.startswith(
        "At h/2 the solid has about 8,000,000 voxels and the box around it about 32,000,000 "
        "cells: 8 times as many as at h, the cube of the refinement factor of the check. "
    )
    assert (
        "The whole check took about 6.3 to 52.3 s on the measurement computer "
        "for shapes with few triangles and 1 million voxels or more in the metal at h. "
        "A model with many triangles can take longer, even with fewer voxels. "
    ) in text
    # 149 MiB + 4e6 cells x 338 B + 1e6 voxels x 461 B: the window and its child (issue #2892)
    assert "about 1.8 GiB, from the cells of the box and the voxels in the metal at h." in text
    assert "measured only on a plain block" not in text  # 1e6 at h: all shapes were measured
    assert "extrapolation" not in text
    assert "do not include that" not in text
    assert "one computer only" in text
    assert "a slower computer takes longer" in text
    assert _panel(analyzed).convergence is None


@pytest.mark.parametrize("over_the_limit", [True, False])
def test_a_check_over_the_cell_limit_is_refused_without_the_question(
    analyzed: MainWindow, monkeypatch: pytest.MonkeyPatch, over_the_limit: bool
) -> None:
    """Issue #3065: the window asked for time and memory and then refused the check."""
    from PySide6.QtWidgets import QMessageBox

    from mrfoundry.app.hot_spot_cost import convergence_check_cost
    from mrfoundry.mesh import generate_voxel_grid

    _find(analyzed)
    shown = analyzed.shown_analysis
    assert shown is not None
    fine = generate_voxel_grid(_dumbbell(), [step / 2 for step in shown.spacing_m])
    limit = fine.grid.cell_count - (1 if over_the_limit else 0)
    monkeypatch.setattr("mrfoundry.app.feeding_zone_extras_job.MAX_CELLS", limit)

    def large_cost(_count: int, *, cells_at_h: int, in_child_process: bool) -> object:
        return convergence_check_cost(
            1_000_000, cells_at_h=4_000_000, in_child_process=in_child_process
        )

    monkeypatch.setattr("mrfoundry.app.main_window_zones.convergence_check_cost", large_cost)
    asked: list[str] = []

    def decline(_parent: object, title: str, *_rest: object) -> object:
        asked.append(title)
        return QMessageBox.StandardButton.No

    monkeypatch.setattr(QMessageBox, "question", decline)
    failed: list[tuple[str, str, str]] = []
    monkeypatch.setattr(
        QMessageBox,
        "exec",
        lambda box: failed.append((box.windowTitle(), box.text(), box.detailedText())),
    )
    assert not analyzed.check_hot_spot_convergence()
    assert not analyzed.is_busy
    if not over_the_limit:
        assert asked == ["Check convergence (h/2)"]
        assert failed == []
        return
    assert asked == []
    [(title, text, detail)] = failed
    assert title == "Convergence check failed"
    assert text == (
        "The convergence of the hot spots could not be checked:\n"
        "The finer voxel grid of the check (half the voxel spacing of the shown analysis) "
        "would exceed the cell limit. Run the analysis with a coarser resolution first, "
        "then check the convergence again."
    )
    assert f"the grid would have {limit + 1} cells, more than max_cells={limit}" in detail


def test_closing_the_window_during_the_convergence_check_is_refused(
    analyzed: MainWindow,
) -> None:
    _find(analyzed)
    assert analyzed.check_hot_spot_convergence()
    assert not analyzed.close()
    assert analyzed.statusBar().currentMessage() == analyzed.close_refused_text()
    _wait_idle(analyzed)
    assert _panel(analyzed).convergence is not None


def test_a_failed_routes_job_shows_the_error_dialog(
    analyzed: MainWindow, monkeypatch: pytest.MonkeyPatch
) -> None:
    from PySide6.QtWidgets import QMessageBox

    def fail(*_args: object) -> None:
        raise ValueError("riser zone 9 is not a zone label")

    monkeypatch.setattr("mrfoundry.app.main_window_zones.run_feeding_routes", fail)
    shown: list[str] = []
    monkeypatch.setattr(QMessageBox, "exec", lambda box: shown.append(box.windowTitle()))
    _find(analyzed)
    _panel(analyzed).select_zone(1)
    _wait_for_job(analyzed, analyzed.find_feeding_routes())
    assert shown == ["Feeding routes failed"]
    assert _panel(analyzed).routes is None


def _failed_convergence_dialogs(
    analyzed: MainWindow, monkeypatch: pytest.MonkeyPatch, error: Exception
) -> list[tuple[str, str, str]]:
    """Title, text and detailed text of the dialogs shown when the convergence job fails."""
    from PySide6.QtWidgets import QMessageBox

    def fail(*_args: object, **_options: object) -> None:
        raise error

    monkeypatch.setattr("mrfoundry.app.child_jobs.hot_spot_convergence", fail)
    shown: list[tuple[str, str, str]] = []
    monkeypatch.setattr(
        QMessageBox,
        "exec",
        lambda box: shown.append((box.windowTitle(), box.text(), box.detailedText())),
    )
    _find(analyzed)
    _wait_for_job(analyzed, analyzed.check_hot_spot_convergence())
    assert _panel(analyzed).convergence is None
    return shown


def test_the_convergence_check_uses_the_chosen_number_of_threads(
    analyzed: MainWindow, monkeypatch: pytest.MonkeyPatch
) -> None:
    from mrfoundry.analysis.hot_spot_convergence import hot_spot_convergence
    from mrfoundry.app import child_jobs, main_window_zones

    seen: list[object] = []

    def check(*args: Any, **options: Any) -> HotSpotConvergence:
        seen.append(options["parallel"])
        return hot_spot_convergence(*args, **options)

    monkeypatch.setattr(main_window_zones, "chosen_threads", lambda _window: 3)
    monkeypatch.setattr(child_jobs, "hot_spot_convergence", check)
    _find(analyzed)
    _wait_for_job(analyzed, analyzed.check_hot_spot_convergence())
    assert seen == [3]
    assert _panel(analyzed).convergence is not None


def test_a_cell_limit_in_the_convergence_check_names_the_finer_grid_of_the_check(
    analyzed: MainWindow, monkeypatch: pytest.MonkeyPatch
) -> None:
    from mrfoundry.mesh import CellLimitError

    detail = "the grid would have 126506008 cells, more than max_cells=100000000"
    shown = _failed_convergence_dialogs(analyzed, monkeypatch, CellLimitError(detail))
    assert [title for title, _text, _detail in shown] == ["Convergence check failed"]
    text = shown[0][1]
    assert text == (
        "The convergence of the hot spots could not be checked:\n"
        "The finer voxel grid of the check (half the voxel spacing of the shown analysis) "
        "would exceed the cell limit. Run the analysis with a coarser resolution first, "
        "then check the convergence again."
    )
    assert "Enter a coarser voxel spacing" not in text  # the check has no spacing to enter
    assert detail not in text  # English detail only under "Show Details..."
    assert detail in shown[0][2]


def test_other_convergence_errors_keep_the_general_error_text(
    analyzed: MainWindow, monkeypatch: pytest.MonkeyPatch
) -> None:
    from mrfoundry.app.error_texts import describe_error

    error = ValueError("the mesh is not the mesh of the field")
    shown = _failed_convergence_dialogs(analyzed, monkeypatch, error)
    assert [(title, text) for title, text, _detail in shown] == [
        (
            "Convergence check failed",
            "The convergence of the hot spots could not be checked:\n" + describe_error(error),
        )
    ]


def test_the_cell_limit_text_of_the_convergence_check_is_translated(
    analyzed: MainWindow, monkeypatch: pytest.MonkeyPatch
) -> None:
    from mrfoundry.mesh import CellLimitError

    analyzed.set_language("pl")
    shown = _failed_convergence_dialogs(analyzed, monkeypatch, CellLimitError("too many cells"))
    assert [title for title, _text, _detail in shown] == ["Sprawdzenie zbieżności nie powiodło się"]
    assert shown[0][1].endswith(
        "Drobniejsza siatka wokselowa sprawdzenia (połowa rozmiaru woksela pokazanej analizy) "
        "przekroczyłaby limit liczby komórek. Najpierw wykonaj analizę z mniejszą "
        "rozdzielczością, a potem ponownie sprawdź zbieżność."
    )


def test_extra_texts_follow_the_language(analyzed: MainWindow) -> None:
    _find(analyzed)
    panel = _panel(analyzed)
    panel.select_zone(1)
    _wait_for_job(analyzed, analyzed.find_feeding_routes())
    _wait_for_job(analyzed, analyzed.check_hot_spot_convergence())
    analyzed.set_language("pl")
    assert panel.selected_zones == (1,)  # the choice survives the retranslation
    assert panel.convergence_button.text() == "Sprawdź z&bieżność (h/2)"
    assert panel.routes_button.text() == "&Drogi zasilania"
    assert "h/2: 2,5 mm" in panel.convergence_label.text()
    assert "Zbieżność" in panel.convergence_label.text()
    assert "Największe odsunięcie od obszaru położenia" in panel.convergence_label.text()
    assert "nadlew" in panel.routes_label.text()
    header = panel.route_table.horizontalHeaderItem(1)
    assert header is not None
    assert header.text() == "Strefa z nadlewem"
    assert "izolowanym gorącym węzłem" in panel.routes_warnings_label.text()


@pytest.mark.parametrize("language", ["en", "pl"])
def test_mnemonics_of_the_feeding_zone_panel_are_unique(
    analyzed: MainWindow, language: str
) -> None:
    _find(analyzed)
    analyzed.set_language(language)
    panel = _panel(analyzed)
    texts = [
        panel.markers_check.text(),
        panel.convergence_button.text(),
        panel.routes_button.text(),
    ]
    letters = [text[text.index("&") + 1].lower() for text in texts]
    assert len(set(letters)) == len(letters)


def test_the_highlighted_zone_is_the_row_last_clicked_not_the_smallest_label(
    analyzed: MainWindow,
) -> None:
    from PySide6.QtCore import QItemSelectionModel

    from mrfoundry.app.feeding_zone_panel import NO_ZONE

    _find(analyzed)
    panel = _panel(analyzed)
    emitted: list[int] = []
    panel.zone_selected.connect(emitted.append)
    model = panel.zone_table.selectionModel()
    index = panel.zone_table.model().index
    flags = QItemSelectionModel.SelectionFlag
    model.select(index(0, 0), flags.Select | flags.Rows)  # zone 1 chosen first
    model.setCurrentIndex(index(1, 0), flags.NoUpdate)
    model.select(index(1, 0), flags.Select | flags.Rows)  # zone 2 clicked last
    assert panel.selected_zones == (1, 2)
    assert emitted[-1] == 2  # not selected_zones[0]
    # unchoosing the current row falls back to the first chosen zone
    model.select(index(1, 0), flags.Deselect | flags.Rows)
    assert emitted[-1] == 1
    panel.select_zone(NO_ZONE)
    assert emitted[-1] == NO_ZONE


def test_tab_leaves_the_read_only_tables(analyzed: MainWindow) -> None:
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QWidget

    _find(analyzed)
    panel = _panel(analyzed)
    tables = (panel.zone_table, panel.neck_table, panel.route_table)
    assert [table.tabKeyNavigation() for table in tables] == [False, False, False]
    assert panel.zone_table.rowCount() == 2
    assert panel.neck_table.isVisibleTo(panel)

    # The arrow keys still move inside a table.
    panel.zone_table.setCurrentCell(0, 0)
    panel.zone_table.setFocus()  # a new window has the focus in the 3D view
    QTest.keyClick(panel.zone_table, Qt.Key.Key_Down)
    assert panel.zone_table.currentRow() == 1

    if sys.platform == "win32":
        return  # the window is not shown there (see the fixture), so it has no focus
    panel.zone_table.setCurrentCell(0, 0)
    panel.zone_table.setFocus(Qt.FocusReason.OtherFocusReason)
    QApplication.processEvents()
    # The focus inside the window, which does not change when another window becomes active.
    assert analyzed.focusWidget() is panel.zone_table

    QTest.keyClick(panel.zone_table, Qt.Key.Key_Tab)
    QApplication.processEvents()

    # Focus leaves the zone table instead of moving to its next cell. It reaches the text of
    # the necks label first (Tab reaches the panel labels, #1246), then the neck table.
    assert analyzed.focusWidget() is panel.necks_label
    assert (panel.zone_table.currentRow(), panel.zone_table.currentColumn()) == (0, 0)
    QTest.keyClick(panel.necks_label, Qt.Key.Key_Tab)
    QApplication.processEvents()
    assert analyzed.focusWidget() is panel.neck_table

    # Further Tabs still reach the enabled buttons below the tables.
    reached = []
    for _ in range(len(panel.findChildren(QWidget))):
        focused = analyzed.focusWidget()
        assert focused is not None
        QTest.keyClick(focused, Qt.Key.Key_Tab)
        QApplication.processEvents()
        reached.append(analyzed.focusWidget())
    buttons = [b for b in (panel.convergence_button, panel.routes_button) if b.isEnabled()]
    assert buttons
    assert all(button in reached for button in buttons)


def test_the_tables_carry_accessible_names_in_both_languages(analyzed: MainWindow) -> None:
    from PySide6.QtWidgets import QApplication

    _find(analyzed)
    panel = _panel(analyzed)
    tables = (
        panel.zone_table,
        panel.neck_table,
        panel.neck_comparison_table,
        panel.route_table,
    )
    assert [table.accessibleName() for table in tables] == [
        "Feeding zones",
        "Necks between touching zones",
        "Necks at h and h/2",
        "Feeding routes",
    ]
    analyzed.set_language("pl")
    QApplication.processEvents()
    assert [table.accessibleName() for table in tables] == [
        "Strefy zasilania",
        "Przewężenia między stykającymi się strefami",
        "Przewężenia przy h i h/2",
        "Drogi zasilania",
    ]
    analyzed.set_language("en")
    QApplication.processEvents()
    assert panel.neck_table.accessibleName() == "Necks between touching zones"


def test_position_far_from_the_origin_agrees_with_the_layer_position(window: MainWindow) -> None:
    from mrfoundry.app.feeding_zone_rows import POSITION_SEPARATOR

    # issue #1942: four significant digits are coarser than the 5 mm voxels at 12 m
    far = _dumbbell()
    vertices_m = far.vertices_m + np.array([12.0, -3.0004, 2.50025])
    window.show_surface(SurfaceMesh.from_arrays(vertices_m, far.faces, merge_vertices=False))
    assert window.start_analysis(AnalysisResolution(spacing_mm=_SPACING_MM))
    _wait_idle(window)
    _find(window)
    panel = _panel(window)
    assert panel.analysis is not None
    field_panel = window.field_panel
    for row, zone in enumerate(panel.analysis.zones):
        item = panel.zone_table.item(row, 1)
        assert item is not None
        shown = item.text().split(POSITION_SEPARATOR)
        for axis in range(3):
            field_panel.axis_combo.setCurrentIndex(axis)
            field_panel.slider.setValue(zone.index[axis] + 1)  # layers are counted from 1
            assert field_panel.position_text().endswith(f" = {shown[axis]} mm")
        assert abs(float(shown[0]) - zone.position_m[0] * 1000.0) <= _SPACING_MM / 2


_CHAIN_BOXES_MM = (
    (0.0, (40.0, 40.0, 40.0)),
    (35.0, (30.0, 16.0, 16.0)),
    (85.0, (70.0, 70.0, 70.0)),
    (135.0, (30.0, 20.0, 20.0)),
    (175.0, (50.0, 50.0, 50.0)),
    (210.0, (20.0, 10.0, 10.0)),
    (235.0, (30.0, 30.0, 30.0)),
)
"""The model of issue #1957: center x and size of boxes centered on the x axis, in mm."""


def _chain_boxes() -> _Boxes:
    return tuple(
        (
            ((x - size[0] / 2) / 1e3, -size[1] / 2e3, -size[2] / 2e3),
            ((x + size[0] / 2) / 1e3, size[1] / 2e3, size[2] / 2e3),
        )
        for x, size in _CHAIN_BOXES_MM
    )


def _chain() -> SurfaceMesh:
    mesh = t0.boxes_union_mesh(_chain_boxes())
    return SurfaceMesh.from_arrays(mesh.vertices, mesh.faces, merge_vertices=False)


def _show_chain_zones(window: MainWindow, resolution: AnalysisResolution) -> FeedingZonePanel:
    window.show_surface(_chain())
    assert window.start_analysis(resolution)
    _wait_idle(window)
    _find(window)
    return _panel(window)


def _warning_items(text: str) -> list[str]:
    """The warnings of a panel text, without the bullet."""
    return [line.removeprefix("• ") for line in text.splitlines() if line.startswith("• ")]


def test_route_warnings_name_their_zone_and_worst_neck(window: MainWindow) -> None:
    # Issue #1957, example 1: zones 1 and 3 had the same sentence.
    panel = _show_chain_zones(window, AnalysisResolution(thinnest_wall_mm=10.0))
    panel.select_zone(2)
    _wait_for_job(window, window.find_feeding_routes())
    result = panel.routes
    assert result is not None
    assert [route.zone for route in result.routes] == [1, 3, 4]

    english = _warning_items(panel.routes_warnings_label.text())
    window.set_language("pl")
    polish = _warning_items(panel.routes_warnings_label.text())

    assert len(english) == len(set(english)) == len(result.routes) == 3
    assert len(polish) == len(set(polish)) == 3
    assert english[0].startswith(
        "Zone 1, worst neck between zones 1 and 2, position 135; -1.25; -1.25 mm: "
        "A feeding zone without its own riser is an isolated hot spot"
    )
    assert polish[0].startswith(
        "Strefa 1, najgorsze przewężenie między strefami 1 i 2, położenie 135; -1,25; -1,25 mm: "
    )
    for route, en, pl in zip(result.routes, english, polish, strict=True):
        assert en.startswith(f"Zone {route.zone}, worst neck between zones ")
        assert pl.startswith(f"Strefa {route.zone}, najgorsze przewężenie między strefami ")
        assert route.max_deficit_error_m is not None
        error = f"{deficit_error_mm(route.max_deficit_error_m):.2f}"
        assert en.endswith(f" the deficit on this route can be larger, by at most {error} mm.")
        assert pl.endswith(f" może być większy, o co najwyżej {error.replace('.', ',')} mm.")


def test_a_route_across_a_gap_says_so_instead_of_padding_the_neck(window: MainWindow) -> None:
    """Two blocks 0.2 mm apart, which the grid joins (issue #2681)."""
    boxes = (((0.0, 0.0, 0.0), (0.04, 0.04, 0.04)), ((0.0402, 0.028, 0.0), (0.0822, 0.068, 0.04)))
    panel = _zones_of(window, boxes, 4.0)
    panel.select_zone(1)
    _wait_for_job(window, window.find_feeding_routes())
    (item,) = _warning_items(panel.routes_warnings_text())
    assert item.startswith(
        "Zone 2: The route from this feeding zone to the riser leads across a gap"
    )
    assert (
        "The neck between zones 2 and 1 lies in the gap between two bodies. The gap is 0.2 mm"
        in item
    )
    assert "pad the necks" not in item
    assert "the deficit on this route" not in item
    window.set_language("pl")
    (item,) = _warning_items(panel.routes_warnings_text())
    assert "leży w szczelinie między dwiema bryłami. Szczelina ma szerokość 0,2 mm" in item


def test_a_route_across_many_gaps_lists_the_first_ones_and_counts_the_others(
    window: MainWindow,
) -> None:
    boxes = (((0.0, 0.0, 0.0), (0.04, 0.04, 0.04)), ((0.0402, 0.028, 0.0), (0.0822, 0.068, 0.04)))
    panel = _zones_of(window, boxes, 4.0)
    panel.select_zone(1)
    _wait_for_job(window, window.find_feeding_routes())
    assert panel._routes is not None
    (route,) = panel._routes.routes
    (gap,) = route.gaps
    spacing_m = panel._routes.analysis.field.grid.spacing_m
    many = replace(route, gaps=(gap, *[replace(gap, zones=(1,))] * 9))
    text = panel._gaps_text(many, spacing_m)
    assert text.count("Zone 1 runs across a gap of 0.2 mm at") == 7
    assert text.endswith("More gaps on this route: 2.")


def test_an_unfed_zone_names_the_body_that_the_grid_kept_apart(window: MainWindow) -> None:
    """Three cubes of 40 mm in a column, 5 mm apart, with the riser on one at the end."""
    boxes = tuple(((0.0, 0.0, z), (0.04, 0.04, z + 0.04)) for z in (0.0, 0.045, 0.09))
    panel = _zones_of(window, boxes, 4.0)
    assert panel.analysis is not None
    height = {spot.zone: spot.position_m[2] for spot in panel.analysis.hot_spots.hot_spots}
    low, middle, high = sorted(height, key=height.__getitem__)
    panel.select_zone(high)
    _wait_for_job(window, window.find_feeding_routes())
    items = _warning_items(panel.routes_warnings_text())
    (above,) = [item for item in items if item.startswith(f"Zone {middle}:")]
    assert "Add a riser to it." not in above  # one is drawn already
    assert f"Zone {high}, which carries a riser, lies behind a gap of 5 mm at " in above
    (below,) = [item for item in items if item.startswith(f"Zone {low}:")]
    assert f"Zone {middle} lies behind a gap of 5 mm at " in below
    window.set_language("pl")
    assert f"Strefa {high}, na której stoi nadlew, leży za szczeliną o szerokości 5 mm" in (
        panel.routes_warnings_text()
    )


def _import_with_facets_off_by(panel: FeedingZonePanel, error_m: float) -> None:
    """Change the feeding routes of ``panel`` to those of a STEP model with facets of this error."""
    routes = panel._routes
    assert routes is not None
    field = routes.analysis.field
    assert field.surface_mesh is not None
    step = ProvenanceStep(
        name="import",
        timestamp=datetime(2026, 1, 1, tzinfo=UTC),
        parameters={"reader_linear_deflection_m": error_m},
    )
    mesh = field.surface_mesh.with_import("mm", step)
    panel._routes = replace(
        routes, analysis=replace(routes.analysis, field=replace(field, surface_mesh=mesh))
    )


@pytest.mark.parametrize(
    ("other", "risers"),
    [
        (((0.0, 0.0, 0.045), (0.04, 0.04, 0.085)), 1),  # an unfed zone
        (((0.0, 0.0, 0.045), (0.04, 0.04, 0.085)), 2),  # a gap at a riser zone
        (((0.0402, 0.028, 0.0), (0.0822, 0.068, 0.04)), 1),  # a route across a gap
    ],
)
def test_a_gap_that_counts_as_contact_says_so(
    window: MainWindow,
    other: tuple[tuple[float, float, float], tuple[float, float, float]],
    risers: int,
) -> None:
    """A gap no wider than the error of the facets of a STEP model: the modulus takes it for
    contact, so the warning about feeding says that no metal flows across it all the same."""
    panel = _zones_of(window, (((0.0, 0.0, 0.0), (0.04, 0.04, 0.04)), other), 4.0)
    if risers == 1:
        panel.select_zone(1)
    else:
        panel.zone_table.selectAll()
    _wait_for_job(window, window.find_feeding_routes())
    note = "cooling surface, but no metal flows across it."
    (item,) = _warning_items(panel.routes_warnings_text())
    assert note not in item
    _import_with_facets_off_by(panel, 0.006)
    (item,) = _warning_items(panel.routes_warnings_text())
    assert item.endswith(note)
    assert "Where a gap is at most 6 mm wide" in item
    window.set_language("pl")
    (item,) = _warning_items(panel.routes_warnings_text())
    assert item.endswith("ale metal przez nią nie przepływa.")
    # One narrow gap of several is enough.
    routes = panel._routes
    assert routes is not None
    for route in routes.routes:
        for gap in route.gaps:
            wide = replace(gap, gap_m=0.01)
            assert panel._contact_text(routes, replace(route, gaps=(wide, gap)))
            assert not panel._contact_text(routes, replace(route, gaps=(wide,)))


def test_padding_comes_with_the_riser_that_does_not_touch(window: MainWindow) -> None:
    """A cube of 60 mm is fed by one of 100 mm through a bar. Its own riser stands 20 mm above."""
    boxes = (
        ((0.0, 0.0, 0.0), (0.1, 0.1, 0.1)),
        ((0.1, 0.04, 0.04), (0.2, 0.06, 0.06)),
        ((0.2, 0.02, 0.02), (0.26, 0.08, 0.08)),
        ((0.2, 0.02, 0.1), (0.26, 0.08, 0.18)),
    )
    panel = _zones_of(window, boxes, 4.0)
    assert panel.analysis is not None
    spots = panel.analysis.hot_spots.hot_spots
    assert len(spots) == 3
    small, riser = (
        spot.zone
        for spot in sorted(spots, key=lambda spot: spot.position_m[2])
        if spot.position_m[0] > 0.2
    )
    panel.zone_table.selectAll()
    fed = panel.zone_table.item(small - 1, 0)
    assert fed is not None
    fed.setSelected(False)
    _wait_for_job(window, window.find_feeding_routes())
    (item,) = _warning_items(panel.routes_warnings_text())
    assert item.startswith(f"Zone {small}, worst neck between zones")
    assert (
        f"But zone {riser}, which carries a riser, lies behind a gap of 20 mm at 230; 50; 90"
        in item
    )
    assert "do not pad a neck: merge them in CAD and repeat the analysis." in item
    assert "takes it for contact" not in item
    _import_with_facets_off_by(panel, 0.021)
    (item,) = _warning_items(panel.routes_warnings_text())
    assert "takes it for contact" in item
    window.set_language("pl")
    assert f"Jednak strefa {riser}, na której stoi nadlew, leży za szczeliną" in (
        panel.routes_warnings_text()
    )


def test_a_riser_that_does_not_touch_is_named_without_a_route(window: MainWindow) -> None:
    """Two cubes 5 mm apart, both chosen as riser zones: there is no route to check."""
    boxes = (((0.0, 0.0, 0.0), (0.04, 0.04, 0.04)), ((0.0, 0.0, 0.045), (0.04, 0.04, 0.085)))
    _zones_of(window, boxes, 4.0)
    panel = _panel(window)
    panel.zone_table.selectAll()
    _wait_for_job(window, window.find_feeding_routes())
    (item,) = _warning_items(panel.routes_warnings_text())
    assert item.startswith("Zones 1 and 2, position 18; 18; 4")
    assert "There is a gap of 5 mm between two separate bodies here." in item
    window.set_language("pl")
    (item,) = _warning_items(panel.routes_warnings_text())
    assert item.startswith("Strefy 1 i 2, położenie ")
    assert "jest tu szczelina o szerokości 5 mm" in item


def test_the_worst_neck_of_a_route_need_not_be_its_first(window: MainWindow) -> None:
    panel = _show_chain_zones(window, AnalysisResolution(thinnest_wall_mm=10.0))
    panel.select_zone(3)
    _wait_for_job(window, window.find_feeding_routes())
    result = panel.routes
    assert result is not None
    route = result.route(4)
    assert route is not None
    assert route.zones == (4, 2, 1, 3)
    item = _warning_items(panel.routes_warnings_label.text())[-1]
    assert item.startswith("Zone 4, worst neck between zones 1 and 3, position ")


_NEARLY_EQUAL_CUBES = (
    ((0.0, 0.0, 0.0), (0.042, 0.042, 0.042)),
    ((0.042, 0.012, 0.012), (0.08, 0.028, 0.028)),
    ((0.08, 0.0, 0.0), (0.12, 0.04, 0.04)),
)
"""Cubes of 42 mm and 40 mm joined by a 16 mm bar: at 4 mm the grid measures the first one 2 mm
thicker in radius, less than half a voxel diagonal (3.36 mm)."""

_NOT_ENOUGH = re.compile(r"zone \d+, farther from the riser, .*?alone is not enough")


def _inversion_clause(text: str) -> str | None:
    """What a warning says about an inversion, without the case and punctuation that differ
    between one sentence of the command and the sentences of the panel."""
    found = _NOT_ENOUGH.search(text.replace("; ", ". ").lower())
    return found[0] if found is not None else None


def _command_warnings(
    project: Path, riser_zone: int, capsys: pytest.CaptureFixture[str]
) -> list[str]:
    """The warnings about an isolated hot spot that ``mrf hot-spots`` prints for ``project``."""
    from mrfoundry.app import cli

    capsys.readouterr()
    assert cli.main(["hot-spots", str(project), "--riser-zone", str(riser_zone)]) == cli.EXIT_OK
    captured = capsys.readouterr()
    lines = (captured.out + captured.err).splitlines()
    return [line for line in lines if re.search(r"isolated hot spots?: from the riser on", line)]


def test_the_panel_says_the_same_about_an_inversion_as_the_command(
    window: MainWindow, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Issues #1958 and #2542: the panel advised to pad the necks where that is not enough."""
    inversion = (
        "Zone 1, farther from the riser, is thicker than zone 2 by 10.00 mm, so padding the necks "
        "alone is not enough.",
        "Strefa 1, dalsza od nadlewu, jest grubsza niż strefa 2 o 10,00 mm, więc samo pogrubienie "
        "przewężeń nie wystarczy.",
    )
    undecided = (
        "Zone 1, farther from the riser, measures 2.00 mm thicker than zone 2, too little for this "
        "voxel grid to tell which is thicker (limit 3.36 mm). If it is thicker, padding the necks "
        "alone is not enough.",
        "Strefa 1, dalsza od nadlewu, jest w pomiarze grubsza o 2,00 mm niż strefa 2, a to za "
        "mało, żeby ta siatka wokselowa rozstrzygnęła, która jest grubsza (granica 3,36 mm). Jeśli "
        "jest grubsza, samo pogrubienie przewężeń nie wystarczy.",
    )
    # Zone 3 of the chain is fed through zone 1; the route of zone 4 has no inversion.
    for name, boxes, spacing_mm, expected in (
        ("chain", _chain_boxes(), 2.5, {1: inversion, 3: inversion, 4: None}),
        ("nearly_equal", _NEARLY_EQUAL_CUBES, 4.0, {1: undecided}),
    ):
        folder = tmp_path / name
        folder.mkdir()
        window.set_language("en")
        _project_of(window, folder, boxes, spacing_mm)
        _find(window)
        panel = _panel(window)
        panel.select_zone(2)
        _wait_for_job(window, window.find_feeding_routes())
        assert panel.routes is not None
        assert [route.zone for route in panel.routes.routes] == list(expected)
        english = _warning_items(panel.routes_warnings_label.text())
        window.set_language("pl")
        polish = _warning_items(panel.routes_warnings_label.text())

        # The panel has a line for every zone. The command joins those with the same worst neck.
        own = [warning.message for route in panel.routes.routes for warning in route.warnings]
        assert [_inversion_clause(line) for line in english] == [
            _inversion_clause(line) for line in own
        ]
        command = _command_warnings(folder / "model.mrcast", 2, capsys)
        assert len(command) == len(panel.routes.warnings)
        for line, warning in zip(command, panel.routes.warnings, strict=True):
            assert warning.message in line
        for texts, en, pl in zip(expected.values(), english, polish, strict=True):
            if texts is None:
                assert "farther" not in en
                assert "or put a chill on it. Because of the voxel grid" in en
                assert "dalsza" not in pl
                assert "albo zastosuj ochładzalnik. Z powodu siatki wokselowej" in pl
            else:
                assert f"or put a chill on it. {texts[0]} Because of the voxel grid" in en
                assert f"albo zastosuj ochładzalnik. {texts[1]} Z powodu siatki wokselowej" in pl


def test_an_undecided_inversion_that_reads_zero_is_not_named(window: MainWindow) -> None:
    """As in the message of the analysis: a difference of 0.00 mm says nothing to the reader."""
    window.show_surface(_dumbbell())
    assert window.start_analysis(AnalysisResolution(spacing_mm=_SPACING_MM))
    _wait_idle(window)
    _find(window)
    panel = _panel(window)
    panel.select_zone(1)
    _wait_for_job(window, window.find_feeding_routes())
    result = panel.routes
    assert result is not None
    (route,) = result.routes
    for excess_m, named in ((4e-6, False), (6e-6, True)):
        changed = replace(route, undecided_inversion=(2, 1), undecided_inversion_m=excess_m)
        panel.set_routes(replace(result, routes=(changed,)))
        assert ("measures 0.01 mm thicker" in panel.routes_warnings_label.text()) is named
        assert ("farther" in panel.routes_warnings_label.text()) is named
    # An inversion that the grid can tell is always named, never as a difference of 0.00 mm.
    changed = replace(route, inversion=(2, 1), inversion_m=4e-6)
    panel.set_routes(replace(result, routes=(changed,)))
    assert "is thicker than zone 1 by 0.004 mm" in panel.routes_warnings_label.text()


def test_the_zone_of_a_warning_is_found_without_comparing_all_warnings(
    analyzed: MainWindow, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Issue #2691: the comparisons grew with the square of the number of zones."""
    from mrfoundry.project import AnalysisWarning

    _find(analyzed)
    panel = _panel(analyzed)
    analysis = panel.analysis
    assert analysis is not None
    count = 40

    def warning(number: int) -> AnalysisWarning:
        return AnalysisWarning(code="invented", message=f"Invented warning {number}.")

    shared = AnalysisWarning(code="invented", message="Invented warning of two zones.")
    zones = tuple(
        replace(
            analysis.zones[0],
            zone=number,
            warnings=(warning(number), shared) if number in (7, 9) else (warning(number),),
        )
        for number in range(1, count + 1)
    )
    # Equal warnings, but not the same objects as those of the zones.
    warnings = (*(warning(number) for number in range(1, count + 1)), shared, warning(0))
    changed = replace(analysis, zones=zones, warnings=warnings)

    compared = 0
    equal = AnalysisWarning.__eq__

    def counted(self: AnalysisWarning, other: object) -> bool:
        nonlocal compared
        compared += 1
        return equal(self, other)

    panel.set_analysis(changed)
    monkeypatch.setattr(AnalysisWarning, "__eq__", counted)
    lines = panel.warnings_text().splitlines()
    assert compared <= 2 * len(warnings)
    assert lines[1:] == [
        *(f"• Zone {number}: Invented warning {number}." for number in range(1, count + 1)),
        "• Zone 7: Invented warning of two zones.",  # the first of the two zones
        "• Invented warning 0.",  # of no zone
    ]


def test_zone_and_convergence_warnings_name_their_hot_spot(window: MainWindow) -> None:
    # Issue #1957, example 2.
    panel = _show_chain_zones(window, AnalysisResolution(spacing_mm=8.0))
    analysis = panel.analysis
    assert analysis is not None
    _wait_for_job(window, window.check_hot_spot_convergence())
    result = panel.convergence
    assert result is not None
    assert [spot.zone for spot in result.comparison.unmatched_fine] == [3, 4]

    spots = (
        ("1", "h", "87.21; 0; 0"),
        ("2", "h", "174.6; 0; 0"),
        ("3", "h/2", "1.838; -1.944; -1.944"),
        ("4", "h/2", "236.1; -1.944; -1.944"),
    )
    expected = {
        "en": [f"Hot spot {z} at {grid}, position {xyz} mm" for z, grid, xyz in spots],
        "pl": [
            f"Gorący węzeł {z} przy {grid}, położenie {xyz.replace('.', ',')} mm"
            for z, grid, xyz in spots
        ],
    }
    expected["en"][2:2] = ["Grid at h", "Grid at h/2"]
    expected["pl"][2:2] = ["Siatka przy h", "Siatka przy h/2"]
    for language, zone_word in (("en", "Zone"), ("pl", "Strefa")):
        window.set_language(language)
        zone_items = _warning_items(panel.warnings_label.text())
        assert len(zone_items) == len(set(zone_items)) == len(analysis.warnings)
        for zone in analysis.zones:
            names = (f"hot spot {zone.zone} ", f"modulus of zone {zone.zone},")
            own = [w for w in analysis.warnings if any(name in w.message for name in names)]
            named = [i for i in zone_items if i.startswith(f"{zone_word} {zone.zone}: ")]
            assert len(named) == len(own)

        items = _warning_items(panel.convergence_label.text())
        assert len(items) == len(set(items)) == len(result.warnings) == 7
        # The fifth is the changed number of hot spots, which belongs to both grids.
        named_items = items[:4] + items[5:]
        assert [item.split(": ")[0] for item in named_items] == expected[language]


def _shared_warning(quantity: str) -> AnalysisWarning:
    from mrfoundry.project import AnalysisWarning

    return AnalysisWarning(code="out_of_range", message="shared", quantity=quantity, value=0.2)


@pytest.mark.parametrize(
    "quantity",
    [
        MODULUS_REFERENCE_VOLUME_QUANTITY,
        MODULUS_VOLUME_DEVIATION_QUANTITY,
        *MODULUS_VOLUME_COUNTED_QUANTITIES.values(),
        SURFACE_BODIES_QUANTITY,
        ZONE_REFERENCE_VOLUME_QUANTITY,
    ],
)
def test_a_warning_about_the_whole_casting_names_no_zone(
    analyzed: MainWindow, quantity: str
) -> None:
    _find(analyzed)
    panel = _panel(analyzed)
    result = panel.analysis
    assert result is not None
    warning = _shared_warning(quantity)
    zones = tuple(replace(zone, warnings=(warning,)) for zone in result.zones)
    panel.set_analysis(replace(result, zones=zones, warnings=(warning,)))
    (item,) = _warning_items(panel.warnings_label.text())
    assert not item.startswith("Zone")


def test_missing_cooling_surface_names_its_zone(analyzed: MainWindow) -> None:
    # The share is that of the zone, unless the casting is one zone and the analysis said it.
    _find(analyzed)
    panel = _panel(analyzed)
    result = panel.analysis
    assert result is not None
    warning = _shared_warning(MODULUS_UNATTRIBUTED_SURFACE_QUANTITY)
    zones = (replace(result.zones[0], warnings=(warning,)), *result.zones[1:])
    changed = replace(result, zones=zones, warnings=(warning,))
    panel.set_analysis(changed)
    (item,) = _warning_items(panel.warnings_label.text())
    assert item.startswith("Zone 1: ")
    assert "up to 20.0 % of its cooling surface" in item
    panel.set_analysis(changed, stored_warnings=(warning,))
    (item,) = _warning_items(panel.warnings_label.text())
    assert not item.startswith("Zone")


def test_the_summary_says_how_the_volumes_were_taken(analyzed: MainWindow) -> None:
    _find(analyzed)
    panel = _panel(analyzed)
    result = panel.analysis
    assert result is not None
    assert "The volumes of the zones are exact." in panel.summary_text()
    counted = replace(
        result.volumes,
        method=VolumeMethod.VOXEL_COUNT,
        fallback=VolumeFallback.UNDETERMINED_CELLS,
    )
    panel.set_analysis(replace(result, volumes=counted))
    assert "are counted in whole voxels" in panel.summary_text()
    sampled = RuleWarning(
        code=WarningCode.OUT_OF_RANGE,
        message="sampled",
        quantity=MODULUS_VOLUME_SAMPLED_QUANTITY,
        value=0.002,
    )
    moduli = (replace(result.moduli[0], warnings=(sampled,)), *result.moduli[1:])
    panel.set_analysis(replace(result, moduli=moduli))
    assert "are estimated where bodies of the model overlap" in panel.summary_text()


# Two separate 40 mm cubes with a gap of 1 mm, which a grid of 4.5 mm closes (issue #2262).
_TWO_CUBES = (
    ((0.0, 0.0, 0.0), (0.04, 0.04, 0.04)),
    ((0.041, 0.0, 0.0), (0.081, 0.04, 0.04)),
)
# Two 60 mm legs with 13 mm walls: at 9 mm the voxel volume is far from the model volume.
_ANGLE = (
    ((0.0, 0.0, 0.0), (0.06, 0.013, 0.06)),
    ((0.0, 0.013, 0.0), (0.013, 0.06, 0.06)),
)
# Two 40 mm cubes joined by a 10 mm bar: at 4 mm both steps find the bar too thin.
_THIN_BAR = (
    ((0.0, 0.0, 0.0), (0.04, 0.04, 0.04)),
    ((0.08, 0.0, 0.0), (0.12, 0.04, 0.04)),
    ((0.04, 0.015, 0.015), (0.08, 0.025, 0.025)),
)
# A 60 mm cube with a thin web to a 50 mm cube on each of two sides (issue #2599).
_WEBS = (
    ((0.0, 0.0, 0.0), (0.06, 0.06, 0.06)),
    ((0.06, 0.0275, 0.02), (0.082, 0.0325, 0.026)),
    ((0.082, 0.0, 0.0), (0.132, 0.05, 0.05)),
    ((-0.022, 0.0275, 0.02), (0.0, 0.0325, 0.026)),
    ((-0.072, 0.0, 0.0), (-0.022, 0.05, 0.05)),
)
# A 0.4 mm cube: its size suggests a wrong length unit, which the import warns about.
_TINY_CUBE = (((0.0, 0.0, 0.0), (0.0004, 0.0004, 0.0004)),)

_Boxes = tuple[tuple[tuple[float, float, float], tuple[float, float, float]], ...]


def _zones_of(window: MainWindow, boxes: _Boxes, spacing_mm: float) -> FeedingZonePanel:
    mesh = t0.boxes_union_mesh(boxes)
    window.show_surface(SurfaceMesh.from_arrays(mesh.vertices, mesh.faces, merge_vertices=False))
    assert window.start_analysis(AnalysisResolution(spacing_mm=spacing_mm))
    _wait_idle(window)
    _find(window)
    return _panel(window)


def _project_of(window: MainWindow, folder: Path, boxes: _Boxes, spacing_mm: float) -> None:
    """Import ``boxes`` into a new project of ``window`` and analyze them."""
    model = folder / "model.stl"
    t0.boxes_union_mesh(boxes).export(model, file_type="stl")
    assert window.create_project(model, "m", folder / "model.mrcast")
    _wait_idle(window)
    assert window.start_analysis(AnalysisResolution(spacing_mm=spacing_mm))
    _wait_idle(window)


# Meters. A block with a fin of 1 mm that no voxel of 5 mm finds: one zone.
_BLOCK_AND_FIN = (
    ((0.0, 0.0, 0.0), (0.05, 0.06, 0.06)),
    ((0.05, 0.0, 0.0306), (0.1, 0.06, 0.0316)),
)


@pytest.fixture
def counted_volume(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every volume counted in voxels, as for a model without usable volume fractions: surface with
    no voxel near it stays missing from the modulus then."""
    monkeypatch.setattr(
        "mrfoundry.mesh.volume_attribution._fraction_source",
        lambda grid, surface: VolumeFallback.UNDETERMINED_CELLS,
    )


@pytest.mark.usefixtures("counted_volume")
def test_the_warning_of_a_casting_with_one_zone_is_listed_once(window: MainWindow) -> None:
    """Also when an earlier version stored it and called the casting "region 1" (issue #2641)."""
    # Calculated here and not by the window, whose child process has the exact volume.
    solid = t0.boxes_union_mesh(_BLOCK_AND_FIN)
    mesh = SurfaceMesh.from_arrays(solid.vertices, solid.faces, merge_vertices=False)
    casting = analyze_casting_model(mesh, 0.005)
    analysis = analyze_hot_spots(casting, mesh)
    assert len(analysis.zones) == 1
    stored = casting.warnings
    panel = _panel(window)
    panel.set_analysis(analysis, stored)
    old = tuple(
        w.model_copy(update={"message": w.message.replace("of the casting has", "of region 1 has")})
        for w in stored
    )
    assert old != stored
    items = _warning_items(panel.warnings_label.text())
    assert len(items) == len(stored)
    assert not any("Zone 1" in item for item in items)
    panel.set_analysis(analysis, old)
    assert _warning_items(panel.warnings_label.text()) == items


def test_a_zone_without_a_modulus_for_a_riser_has_the_warning_sign(window: MainWindow) -> None:
    # Issue #2528: more than 30 % of the metal is in fins of 3 mm that have no voxel of 10 mm.
    block = ((0.0, 0.0, 0.0), (0.06, 0.06, 0.06))
    fins = [((0.06, y, 0.0), (0.16, y + 0.003, 0.06)) for y in (0.0085, 0.0185, 0.0285, 0.0385)]
    fins += [((-0.1, y, 0.0), (0.0, y + 0.003, 0.06)) for y in (0.0085, 0.0185, 0.0285, 0.0385)]
    panel = _zones_of(window, (block, *fins), 10.0)
    item = panel.zone_table.item(0, 6)
    assert item is not None
    assert item.text().endswith(" \u26a0")
    assert "Size no riser on this voxel grid" in item.toolTip()


def test_a_modulus_that_is_too_small_for_a_riser_has_the_warning_sign(window: MainWindow) -> None:
    # Issue #2528: V/A counts the fin, and the block freezes later than that.
    block = ((0.0, 0.0, 0.0), (0.05, 0.06, 0.06))
    fin = ((0.05, 0.0, 0.0306), (0.06, 0.06, 0.0316))
    panel = _zones_of(window, (block, fin), 5.0)
    item = panel.zone_table.item(0, 6)
    assert item is not None
    assert item.text().endswith(" \u26a0")
    assert "Size a riser from " in item.toolTip()
    panel = _zones_of(window, (block,), 5.0)
    item = panel.zone_table.item(0, 6)
    assert item is not None
    assert "\u26a0" not in item.text()


def test_the_warning_about_a_closed_gap_is_shown_with_the_zones(window: MainWindow) -> None:
    """Issue #2262: the panel said "No warnings." although the grid had closed the gap."""
    panel = _zones_of(window, _TWO_CUBES, 4.5)
    assert panel.analysis is not None
    assert len(panel.analysis.zones) == 1  # the two cubes became one
    assert panel.analysis.warnings == ()  # the hot spot step cannot see it
    for language, start, pair in (
        (
            "en",
            "Separate bodies of the casting model nearly touch but have a gap between them "
            "(pairs of bodies: 1)",
            "1 mm at",
        ),
        (
            "pl",
            "Oddzielne bryły modelu odlewu prawie się stykają, ale jest między nimi szczelina "
            "(par brył: 1)",
            "1 mm",
        ),
    ):
        window.set_language(language)
        # One gap, one text: not also a closed gap and one below a voxel diagonal (issue #2681).
        (item,) = _warning_items(panel.warnings_label.text())
        assert item.startswith(start)
        assert pair in item
        assert panel.warnings_label.text() == window.field_panel.warnings_label.text()


def test_the_stored_warnings_are_those_of_the_selected_analysis(
    window: MainWindow, tmp_path: Path
) -> None:
    _project_of(window, tmp_path, _TWO_CUBES, 4.5)
    # Two voxels are less than the gap of 1 mm, so this analysis has nothing to warn about.
    assert window.start_analysis(AnalysisResolution(spacing_mm=0.49))
    _wait_idle(window)
    panel = _panel(window)
    for index, zones, warnings in ((0, 1, 1), (1, 2, 0), (0, 1, 1)):
        window.show_stored_analysis(index)
        _wait_idle(window)
        assert panel.warnings_label.text() == ""  # the zones of the other analysis are gone
        _find(window)
        assert panel.analysis is not None
        assert len(panel.analysis.zones) == zones
        assert len(_warning_items(panel.warnings_label.text())) == warnings
        assert (panel.warnings_label.text() == "No warnings.") is (warnings == 0)


@pytest.mark.parametrize(
    ("language", "start"),
    [
        ("en", "The distance fields at h and h/2 are not measured the same way:"),
        ("pl", "Pola odległości przy h i h/2 nie są mierzone w ten sam sposób:"),
    ],
)
def test_a_check_with_two_kinds_of_field_has_its_own_text(
    window: MainWindow, language: str, start: str
) -> None:
    from mrfoundry.analysis.convergence import DISTANCE_REFERENCE_QUANTITY
    from mrfoundry.project import AnalysisWarning

    window.set_language(language)
    warning = AnalysisWarning(
        code="low_confidence", quantity=DISTANCE_REFERENCE_QUANTITY, message="English only"
    )
    assert window.field_panel.warning_message(warning).startswith(start)


def test_stored_warnings_come_first_and_the_same_text_once(
    window: MainWindow, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The volume counted in voxels, as for a model without usable volume fractions.
    monkeypatch.setattr(
        "mrfoundry.mesh.volume_attribution._fraction_source",
        lambda grid, surface: VolumeFallback.UNDETERMINED_CELLS,
    )
    panel = _zones_of(window, _ANGLE, 9.0)
    shown, analysis = window.shown_analysis, panel.analysis
    assert shown is not None
    assert analysis is not None
    # Both steps check the voxel volume; the messages differ, the translated sentence does not.
    for warnings in (shown.warnings, analysis.warnings):
        assert MODULUS_VOLUME_DEVIATION_QUANTITY in [w.quantity for w in warnings]
    items = _warning_items(panel.warnings_label.text())
    assert len(items) == len(set(items))
    stored = _warning_items(window.field_panel.warnings_label.text())
    kept = [item for item in stored if "across the thinnest wall" not in item]
    assert items[: len(kept)] == kept
    assert len([item for item in items if "across the thinnest wall" in item]) <= 1


@pytest.mark.parametrize(("stored_version", "warns"), [("4", True), (ANALYSIS_VERSION, False)])
def test_zones_of_an_old_distance_field_come_with_a_notice(
    window: MainWindow, tmp_path: Path, stored_version: str, warns: bool
) -> None:
    """Issue #2579: the zones of a stored field of an older version looked like any other."""
    _project_of(window, tmp_path, _TWO_CUBES, 4.5)
    shown = window.shown_analysis
    assert shown is not None
    assert shown.record is not None
    old = replace(shown, record=shown.record.model_copy(update={"version": stored_version}))
    window._show_analysis(old, stored=True)
    _find(window)
    assert shown.warnings  # the notice comes before them
    items = _warning_items(_panel(window).warnings_label.text())
    notices = [item for item in items if "older distance analysis" in item]
    assert len(notices) == warns
    assert len(items) == len(shown.warnings) + warns
    if warns:
        assert items.index(notices[0]) == 0
        # The project itself holds the current analysis, so the notice names it (issue #2775).
        assert notices[0].endswith("is current: show that one instead.")


def test_a_thin_wall_found_by_both_steps_is_listed_once(window: MainWindow) -> None:
    panel = _zones_of(window, _THIN_BAR, 4.0)
    shown, analysis = window.shown_analysis, panel.analysis
    assert shown is not None
    assert analysis is not None
    assert len(shown.warnings) == len(analysis.warnings) == 1
    (item,) = _warning_items(panel.warnings_label.text())
    assert item.startswith("Only 2.00 voxels across the thinnest wall")


def test_a_stored_import_warning_is_shown_with_the_zones(
    window: MainWindow, tmp_path: Path
) -> None:
    _project_of(window, tmp_path, _TINY_CUBE, 0.05)
    _find(window)
    panel = _panel(window)
    for language in ("en", "pl"):
        window.set_language(language)
        (item,) = _warning_items(panel.warnings_label.text())
        assert [item] == _warning_items(window.field_panel.warnings_label.text())


def test_a_moved_and_an_unfed_hot_spot_are_named(analyzed: MainWindow) -> None:
    from mrfoundry.analysis.feeding import feeding_routes
    from mrfoundry.analysis.hot_spot_convergence import HOT_SPOT_POSITION_OFFSET_QUANTITY
    from mrfoundry.core.validity import RuleWarning, WarningCode

    _find(analyzed)
    panel = _panel(analyzed)
    _wait_for_job(analyzed, analyzed.check_hot_spot_convergence())
    result, analysis = panel.convergence, panel.analysis
    assert result is not None
    assert analysis is not None
    # Two equal warnings: only the pair they belong to tells them apart. The labels and the
    # positions at h/2 are made to differ from those at h.
    matches = tuple(
        replace(
            match,
            fine_zone=3 - match.coarse_zone,
            fine_position_m=(9.0, 9.0, 9.0),
            warning=RuleWarning(
                code=WarningCode.OUT_OF_RANGE,
                quantity=HOT_SPOT_POSITION_OFFSET_QUANTITY,
                value=0.01,
                message="moved",
            ),
        )
        for match in result.comparison.matches
    )
    warnings = tuple(match.warning for match in matches if match.warning is not None)
    comparison = replace(result.comparison, matches=matches, warnings=warnings)
    panel.set_convergence(replace(result, comparison=comparison))
    panel.set_routes(feeding_routes(analysis.hot_spots, ()))

    moved = _warning_items(panel.convergence_label.text())
    spacing_m = result.coarse.field.grid.spacing_m
    positions = ["; ".join(position_mm_texts(m.coarse_position_m, spacing_m)) for m in matches]
    assert [item.split(": ")[0] for item in moved] == [
        f"Hot spot 1 at h, position {positions[0]} mm, matched with hot spot 2 at h/2",
        f"Hot spot 2 at h, position {positions[1]} mm, matched with hot spot 1 at h/2",
    ]
    unfed = _warning_items(panel.routes_warnings_label.text())
    assert [item.split(": ")[0] for item in unfed] == ["Zone 1", "Zone 2"]
    analyzed.set_language("pl")
    moved = _warning_items(panel.convergence_label.text())
    assert moved[1].startswith("Gorący węzeł 2 przy h, położenie ")
    assert ", dopasowany do gorącego węzła 1 przy h/2: " in moved[1]


@pytest.fixture
def sized_window(
    qapp: QApplication,
    tmp_path: Path,
    dispose_window: Callable[[QApplication, MainWindow], None],
) -> Iterator[Callable[[tuple[int, int] | None], MainWindow]]:
    """Open a window (without the 3D view, so it can be shown everywhere) of a given size.

    ``None`` keeps the size and the dock layout stored by the window closed before it.
    """
    from PySide6.QtCore import QSettings

    from mrfoundry.app.main import create_main_window

    opened: list[MainWindow] = []

    def open_window(size_px: tuple[int, int] | None) -> MainWindow:
        settings = QSettings(str(tmp_path / "sized.ini"), QSettings.Format.IniFormat)
        main_window = create_main_window(qapp, settings, language="en", view_3d=False)
        opened.append(main_window)
        if size_px is not None:
            main_window.resize(*size_px)
        main_window.show()
        qapp.processEvents()
        return main_window

    yield open_window
    for main_window in opened:
        _wait_idle(main_window)
        main_window.set_language("en")
        dispose_window(qapp, main_window)


def _analyze_dumbbell(window: MainWindow) -> None:
    window.show_surface(_dumbbell())
    assert window.start_analysis(AnalysisResolution(spacing_mm=_SPACING_MM))
    _wait_idle(window)


def _find_and_lay_out(window: MainWindow) -> None:
    from PySide6.QtWidgets import QApplication

    _find(window)
    QApplication.processEvents()


def _set_panel_height(window: MainWindow, height_px: int) -> None:
    """Do what dragging the edge between the view and the panel does."""
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication

    window.resizeDocks([_panel(window)], [height_px], Qt.Orientation.Vertical)
    QApplication.processEvents()
    assert _panel(window).height() == height_px


@pytest.mark.parametrize("size_px", [(1920, 1080), (1280, 720)])
def test_the_panel_leaves_the_view_the_larger_part_of_the_height(
    sized_window: Callable[[tuple[int, int] | None], MainWindow], size_px: tuple[int, int]
) -> None:
    window = sized_window(size_px)
    _analyze_dumbbell(window)
    view = window.centralWidget()
    assert view is not None
    # A screen smaller than the window (a Windows CI runner) may make the window smaller, so
    # the heights are compared with each other, not with the size asked for.
    height_before = view.height()
    _find_and_lay_out(window)
    panel = _panel(window)
    assert view.height() > panel.height()
    assert view.height() > height_before / 2
    # The scroll bar reaches what does not fit.
    assert panel.scroll_area.verticalScrollBar().maximum() > 0


@pytest.mark.parametrize("height_px", [200, 400])
def test_a_height_the_user_gave_the_panel_is_kept(
    sized_window: Callable[[tuple[int, int] | None], MainWindow], height_px: int
) -> None:
    window = sized_window((1280, 720))
    _analyze_dumbbell(window)
    _find_and_lay_out(window)
    _set_panel_height(window, height_px)
    _find_and_lay_out(window)  # the panel stays shown
    assert _panel(window).height() == height_px
    _analyze_dumbbell(window)  # hides the panel
    assert _panel(window).isHidden()
    _find_and_lay_out(window)
    assert _panel(window).height() == height_px

    window.close()
    reopened = sized_window(None)
    _analyze_dumbbell(reopened)
    _find_and_lay_out(reopened)
    assert _panel(reopened).height() == height_px


def test_the_height_is_limited_only_below_the_view(
    sized_window: Callable[[tuple[int, int] | None], MainWindow],
) -> None:
    from PySide6.QtCore import Qt

    window = sized_window((1280, 720))
    _analyze_dumbbell(window)
    _find_and_lay_out(window)
    area = _panel(window).scroll_area
    limited = area.sizeHint().height()
    window.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, _panel(window))
    assert area.sizeHint().height() > limited
    window.addDockWidget(Qt.DockWidgetArea.BottomDockWidgetArea, _panel(window))
    assert area.sizeHint().height() == limited
    _panel(window).setFloating(True)
    assert area.sizeHint().height() > limited


_RESULTS = ("convergence", "routes")


def _result_span(window: MainWindow, result: str) -> tuple[int, int]:
    """Top and bottom of the widgets of ``result``, relative to the visible part."""
    from PySide6.QtCore import QPoint

    panel = _panel(window)
    widgets = {
        "convergence": (panel.convergence_label,),
        "routes": (panel.routes_label, panel.route_table, panel.routes_warnings_label),
    }[result]
    viewport = panel.scroll_area.viewport()
    tops = [widget.mapTo(viewport, QPoint(0, 0)).y() for widget in widgets]
    assert all(widget.isVisible() for widget in widgets)
    return tops[0], tops[-1] + widgets[-1].height()


def _run_for_result(window: MainWindow, result: str) -> None:
    from PySide6.QtWidgets import QApplication

    if result == "convergence":
        started = window.check_hot_spot_convergence()
    else:
        _panel(window).select_zone(1)
        started = window.find_feeding_routes()
    _wait_for_job(window, started)
    QApplication.processEvents()


def _make_result_high(window: MainWindow, result: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """Give ``result`` more lines than the panel shows, whatever the font."""
    text = "\n".join(["line"] * 50)
    monkeypatch.setattr(_panel(window), f"{result}_text", lambda: text)


def _zones_with_panel_height(
    sized_window: Callable[[tuple[int, int] | None], MainWindow], height_px: int
) -> MainWindow:
    window = sized_window((1280, 720))
    _analyze_dumbbell(window)
    _find_and_lay_out(window)
    _set_panel_height(window, height_px)
    return window


@pytest.mark.parametrize("result", _RESULTS)
def test_a_new_result_that_fits_is_scrolled_into_view_as_a_whole(
    sized_window: Callable[[tuple[int, int] | None], MainWindow], result: str
) -> None:
    window = _zones_with_panel_height(sized_window, 400)
    _run_for_result(window, result)
    panel = _panel(window)
    top, bottom = _result_span(window, result)
    visible_px = panel.scroll_area.viewport().height()
    assert bottom - top <= visible_px  # the case this test is about
    assert top >= 0
    assert bottom <= visible_px
    assert panel.height() == 400


@pytest.mark.parametrize("result", _RESULTS)
def test_a_new_result_higher_than_the_visible_part_starts_at_the_top(
    sized_window: Callable[[tuple[int, int] | None], MainWindow],
    monkeypatch: pytest.MonkeyPatch,
    result: str,
) -> None:
    window = _zones_with_panel_height(sized_window, 200)
    _make_result_high(window, result, monkeypatch)
    _run_for_result(window, result)
    panel = _panel(window)
    top, bottom = _result_span(window, result)
    assert bottom - top > panel.scroll_area.viewport().height()  # the case this test is about
    assert top == 0
    assert panel.height() == 200


@pytest.mark.parametrize("result", _RESULTS)
def test_the_panel_scrolls_only_for_a_new_result(
    sized_window: Callable[[tuple[int, int] | None], MainWindow], result: str
) -> None:
    from PySide6.QtWidgets import QApplication

    window = _zones_with_panel_height(sized_window, 200)
    _run_for_result(window, result)
    panel = _panel(window)
    bar = panel.scroll_area.verticalScrollBar()
    assert bar.value() > 0
    bar.setValue(0)
    panel.select_zone(2)
    QApplication.processEvents()
    assert bar.value() == 0
    window.set_language("pl")
    QApplication.processEvents()
    assert bar.value() == 0
    panel.hide()
    panel.show()
    QApplication.processEvents()
    assert bar.value() == 0
    if result == "convergence":
        panel.set_convergence(None)
    else:
        panel.set_routes(None)
    QApplication.processEvents()
    assert bar.value() == 0


@pytest.mark.parametrize("result", _RESULTS)
def test_a_result_that_came_while_the_panel_was_closed_is_shown_when_it_opens(
    sized_window: Callable[[tuple[int, int] | None], MainWindow],
    monkeypatch: pytest.MonkeyPatch,
    result: str,
) -> None:
    from PySide6.QtWidgets import QApplication

    window = _zones_with_panel_height(sized_window, 200)
    _make_result_high(window, result, monkeypatch)
    panel = _panel(window)
    panel.hide()
    _run_for_result(window, result)
    assert panel.isHidden()
    panel.show()
    QApplication.processEvents()
    top, _bottom = _result_span(window, result)
    assert top == 0


@pytest.mark.parametrize("result", _RESULTS)
def test_new_zones_are_shown_from_the_top_after_a_result_scrolled_the_panel(
    sized_window: Callable[[tuple[int, int] | None], MainWindow], result: str
) -> None:
    window = _zones_with_panel_height(sized_window, 200)
    _run_for_result(window, result)
    bar = _panel(window).scroll_area.verticalScrollBar()
    assert bar.value() > 0
    _find_and_lay_out(window)
    assert bar.maximum() > 0
    assert bar.value() == 0


def test_several_long_stored_warnings_leave_the_height_and_can_be_scrolled_to(
    sized_window: Callable[[tuple[int, int] | None], MainWindow],
) -> None:
    from PySide6.QtWidgets import QApplication

    window = _zones_with_panel_height(sized_window, 200)
    panel = _panel(window)
    bar = panel.scroll_area.verticalScrollBar()
    before = bar.maximum()
    warning = _shared_warning("other")
    warnings = [
        warning.model_copy(update={"message": f"Warning {number}. " + 40 * "long text "})
        for number in range(8)
    ]
    panel.set_analysis(panel.analysis, warnings)
    # The label gets its new height in the first pass and the scroll area its range in the next.
    for _pass in range(3):
        QApplication.processEvents()
    assert len(_warning_items(panel.warnings_label.text())) == len(warnings)
    assert panel.height() == 200
    assert bar.value() == 0
    label = panel.warnings_label
    assert label.height() >= label.heightForWidth(label.width())  # nothing is cut off
    assert bar.maximum() > before
    bar.setValue(bar.maximum())
    assert label.visibleRegion().boundingRect().bottom() == label.height() - 1


# -- a parting height typed without Enter ----------------------------------------------


@pytest.fixture
def window_with_plane(
    qapp: QApplication,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    dispose_window: Callable[[QApplication, MainWindow], None],
) -> Iterator[MainWindow]:
    """An active window with the analyzed dumbbell in a saved project, parting plane at 0 mm."""
    import trimesh
    from PySide6.QtCore import QSettings
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QMessageBox

    from mrfoundry.app.main import create_main_window

    mesh = _dumbbell()
    model = tmp_path / "dumbbell.stl"
    trimesh.Trimesh(mesh.vertices_m * 1000.0, mesh.faces).export(model, file_type="stl")
    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    # Without the 3D view the window can also be shown on the Windows CI runner.
    main_window = create_main_window(qapp, settings, language="en", view_3d=False)
    try:
        main_window.show()
        main_window.activateWindow()
        assert QTest.qWaitForWindowActive(main_window), "the keys need an active window"
        assert main_window.create_project(model, "mm", tmp_path / "dumbbell.mrcast")
        _wait_idle(main_window)
        assert main_window.set_mold_top("+z")
        assert main_window.set_parting_plane(0.0)
        # Saves the project first, then analyzes it.
        assert main_window.start_analysis(AnalysisResolution(spacing_mm=_SPACING_MM))
        _wait_idle(main_window)
        assert main_window.shown_analysis is not None
        assert not main_window.is_modified
        yield main_window
    finally:
        _wait_idle(main_window)
        discard = QMessageBox.StandardButton.Discard
        monkeypatch.setattr(main_window, "_ask_save_changes", lambda _path: discard)
        dispose_window(qapp, main_window)


def _type_height(window: MainWindow, text: str) -> None:
    """Type ``text`` into the height of the parting plane and leave it unconfirmed."""
    from PySide6.QtTest import QTest

    spin = window.parting_plane_panel.offset_spin
    spin.setFocus()
    # Not hasFocus(), which also needs the window to be active: it was once False here on Windows
    # CI, probably because of another window.
    assert window.focusWidget() is spin
    spin.selectAll()
    QTest.keyClicks(spin, text)
    assert window.parting_plane is not None
    assert window.parting_plane.offset_m == 0.0  # not taken over while typing


def _assert_height_taken_over(window: MainWindow) -> None:
    assert window.parting_plane is not None
    assert window.parting_plane.offset_m == pytest.approx(0.007)
    assert window.parting_plane_panel.offset_spin.text() == "7.00 mm"
    assert window.is_modified


def _press_in_height_field(
    window: MainWindow, key: Qt.Key, modifier: Qt.KeyboardModifier, job: str
) -> None:
    """Press ``modifier`` + ``key`` in the height field and wait for the end of ``job``."""
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication

    finished: list[str] = []
    window.job_finished.connect(lambda kind, _succeeded: finished.append(kind))
    # Shortcuts work only in the active window. Another window can take its place, but Qt hears of
    # that only when it processes events.
    with pytest.deprecated_call():  # Qt has no other call that does not wait for the desktop
        QApplication.setActiveWindow(window)
    QTest.keyClick(window.parting_plane_panel.offset_spin, key, modifier)
    # Qt keeps the modifier of the last key event as pressed, also for later tests: a row
    # selected with Shift "held" is not the same selection.
    QTest.keyRelease(window, Qt.Key.Key_Shift)
    assert QApplication.keyboardModifiers() == Qt.KeyboardModifier.NoModifier
    deadline = time.monotonic() + _WAIT_TIMEOUT_S
    while not finished:  # a button is pressed for a moment before it is clicked
        assert time.monotonic() < deadline, f"the key did not run the job {job}"
        QTest.qWait(1)
    assert finished == [job]


def test_a_typed_parting_height_is_kept_when_shift_f5_finds_the_hot_spots(
    window_with_plane: MainWindow,
) -> None:
    from PySide6.QtCore import Qt

    from mrfoundry.app.main_window_zones import JOB_HOT_SPOTS

    window = window_with_plane
    _type_height(window, "7")
    _press_in_height_field(window, Qt.Key.Key_F5, Qt.KeyboardModifier.ShiftModifier, JOB_HOT_SPOTS)
    _assert_height_taken_over(window)
    assert _panel(window).analysis is not None


@pytest.mark.parametrize(
    ("button_name", "job"),
    [("convergence_button", "hot_spot_convergence"), ("routes_button", "feeding_routes")],
)
def test_a_typed_parting_height_is_kept_when_alt_and_a_letter_press_a_button(
    window_with_plane: MainWindow, button_name: str, job: str
) -> None:
    """The mnemonic of a button presses it without giving it the focus."""
    from PySide6.QtCore import Qt

    window = window_with_plane
    _find(window)
    _panel(window).select_zone(1)
    button = getattr(_panel(window), button_name)
    assert button.isEnabled()
    letter = button.text()[button.text().index("&") + 1]
    _type_height(window, "7")
    key = getattr(Qt.Key, f"Key_{letter.upper()}")
    _press_in_height_field(window, key, Qt.KeyboardModifier.AltModifier, job)
    _assert_height_taken_over(window)


def test_the_verdict_names_the_necks_and_their_warnings_are_translated(
    analyzed: MainWindow,
) -> None:
    from mrfoundry.analysis.hot_spot_convergence import (
        NECK_RADIUS_CHANGE_QUANTITY,
        NECK_RADIUS_UNCHECKED_QUANTITY,
        NECK_UNMATCHED_QUANTITY,
    )
    from mrfoundry.core.validity import RuleWarning, WarningCode

    _find(analyzed)
    panel = _panel(analyzed)
    _wait_for_job(analyzed, analyzed.check_hot_spot_convergence())
    result = panel.convergence
    assert result is not None
    assert "Result: every hot spot has a counterpart" in panel.convergence_label.text()
    (neck,) = result.comparison.necks
    warnings = tuple(
        RuleWarning(code=WarningCode.OUT_OF_RANGE, quantity=quantity, value=value, message="raw")
        for quantity, value in (
            (NECK_RADIUS_CHANGE_QUANTITY, 0.0025),
            (NECK_UNMATCHED_QUANTITY, 0.0035),
            (NECK_RADIUS_UNCHECKED_QUANTITY, 3.0),
        )
    )
    lost = replace(neck, fine_way_m=0.0, fine_radius_m=None, warning=warnings[1])
    panel.set_convergence(
        replace(result, comparison=replace(result.comparison, necks=(lost,), warnings=warnings))
    )
    text = panel.convergence_label.text()
    assert "Result: the necks depend on the grid." in text
    changed, unmatched, unchecked = _warning_items(text)
    assert unmatched.startswith("Neck between zones 1 and 2 at h (zones 1 and 2 at h/2): ")
    unmatched = unmatched.split(": ", 1)[1]
    assert changed.startswith(
        "When the voxel spacing is halved, the radius of a neck changes by 2.5 mm, "
    )
    assert unmatched.startswith(
        "A neck with a radius of 3.5 mm found at one voxel spacing does not exist at the other"
    )
    assert "was not checked (necks: 3)" in unchecked
    # No grid joins separate bodies here, so the finer spacing is the advice (issue #2950).
    advice = "depend on the grid. Use the finer voxel spacing."
    assert unmatched.endswith(advice)
    assert changed.endswith("it depends on the grid. Use the finer voxel spacing.")
    assert "Use the finer voxel spacing." not in unchecked

    analyzed.set_language("pl")
    text = panel.convergence_label.text()
    assert "Wynik: przewężenia zależą od siatki." in text
    changed, unmatched, unchecked = _warning_items(text)
    assert "promień przewężenia zmienia się o 2,5 mm" in changed
    assert "Przewężenie o promieniu 3,5 mm" in unmatched
    assert "(przewężenia: 3)" in unchecked


def test_many_zones_with_a_thick_part_share_one_line_and_keep_their_text(
    window: MainWindow,
) -> None:
    from PySide6 import QtCore

    lefts = [0.01 + 0.05 * n for n in range(5)]
    bosses = tuple(((x, 0.013, 0.0), (x + 0.024, 0.037, 0.024)) for x in lefts)
    boxes: _Boxes = (((0.0, 0.0, 0.0), (0.25, 0.05, 0.006)), *bosses)
    panel = _zones_of(window, boxes, 2.0)
    lines = [i for i in _warning_items(panel.warnings_label.text()) if "thick part" in i]
    (line,) = lines
    assert line.startswith("Several zones (1, 2, 3, 4, 5): The moduli of many feeding zones")
    last = panel.zone_table.columnCount() - 1
    for row in range(5):
        item = panel.zone_table.item(row, last)
        assert item is not None
        tip = item.toolTip()
        assert tip.startswith("<qt>• ")  # rich text: Qt wraps it
        assert "the thick part alone has a modulus of about" in tip
        spoken = item.data(QtCore.Qt.ItemDataRole.AccessibleDescriptionRole)
        assert "the thick part alone has a modulus of about" in spoken
        assert "<" not in spoken


def test_many_zones_above_their_radius_share_one_line_and_keep_their_text(
    window: MainWindow,
) -> None:
    """Five crosses of issue #3186 above each other: only their middles warn."""
    boxes: list[Any] = []
    for low in (0.15 * n for n in range(5)):
        for x, y, half_x, half_y in (
            (0.0, 0.0, 0.010, 0.049),
            (0.0, 0.0, 0.049, 0.010),
            (0.033, 0.0, 0.016, 0.016),
            (-0.033, 0.0, 0.016, 0.016),
            (0.0, 0.033, 0.016, 0.016),
            (0.0, -0.033, 0.016, 0.016),
        ):
            boxes.append(((x - half_x, y - half_y, low), (x + half_x, y + half_y, low + 0.12)))
    panel = _zones_of(window, tuple(boxes), 2.0)
    lines = [i for i in _warning_items(panel.warnings_label.text()) if "largest sphere" in i]
    (line,) = lines
    assert re.match(r"Several zones \((\d+, ){4}\d+\): The moduli of many feeding zones are", line)
    last = panel.zone_table.columnCount() - 1
    items = [panel.zone_table.item(row, last) for row in range(panel.zone_table.rowCount())]
    tips = [item.toolTip() for item in items if item is not None]
    assert sum("The modulus of a feeding zone, " in tip for tip in tips) == 5


def _own_warning(quantity: str, value: float) -> Any:
    from mrfoundry.core.validity import RuleWarning, WarningCode

    return RuleWarning(code=WarningCode.OUT_OF_RANGE, message="raw", quantity=quantity, value=value)


@pytest.mark.parametrize(
    ("each", "together"),
    [
        ("hot_spot_undecided_volume", "hot_spot_undecided_zones"),
        ("zone_block_modulus", "zone_block_zones"),
        ("modulus_unresolved_walls", "modulus_unresolved_walls_zones"),
        ("modulus_with_contact_gaps", "modulus_with_contact_gaps_zones"),
    ],
)
def test_one_warning_for_many_names_eight_zones_and_counts_the_rest(
    window: MainWindow, each: str, together: str
) -> None:
    """Hundreds of zones do not fit into one line; h and h/2 number them differently."""
    from types import SimpleNamespace

    panel = _panel(window)
    own = _own_warning(each, 0.3)
    one = _own_warning(together, 0.3)
    for warned, english, polish in (
        ([2, 3, 5, 7, 9], "2, 3, 5, 7, 9", "2, 3, 5, 7, 9"),
        (
            [*range(1, 13)],
            "1, 2, 3, 4, 5, 6, 7, 8 and 4 more",
            "1, 2, 3, 4, 5, 6, 7, 8 i jeszcze 4",
        ),
    ):
        zones = tuple(
            SimpleNamespace(zone=n, warnings=(own,) if n in warned else ()) for n in range(1, 15)
        )
        analysis: Any = SimpleNamespace(zones=zones, hot_spots=zones, warnings=(one,))
        for language, names, zone_word, spot_word, at in (
            ("en", english, "Several zones", "Hot spots", "at"),
            ("pl", polish, "Kilka stref", "Gorące węzły", "przy"),
        ):
            window.set_language(language)
            assert panel._zone_subjects(analysis)[one] == f"{zone_word} ({names})"
            assert panel._grid_subject(one, analysis, "h/2") == f"{spot_word} {names} {at} h/2"
        window.set_language("en")


def test_two_warnings_of_a_zone_are_two_lines_of_the_tooltip(window: MainWindow) -> None:
    from PySide6 import QtCore

    from mrfoundry.project import AnalysisWarning

    panel = _zones_of(window, _DUMBBELL_BOXES, 5.0)
    analysis = panel.analysis
    assert analysis is not None
    assert len(analysis.zones) == 2
    pair = tuple(AnalysisWarning(code="out_of_range", message=m) for m in ("a < b", "second"))
    first = replace(analysis.zones[0], warnings=pair[1:])
    panel._analysis = replace(analysis, zones=(first, replace(analysis.zones[1], warnings=pair)))
    panel._fill_tables()
    last = panel.zone_table.columnCount() - 1
    other = panel.zone_table.item(0, last)
    assert other is not None
    assert other.toolTip() == "<qt>• second</qt>"
    item = panel.zone_table.item(1, last)
    assert item is not None
    assert item.toolTip() == "<qt>• a &lt; b<br>• second</qt>"
    assert item.data(QtCore.Qt.ItemDataRole.AccessibleDescriptionRole) == "• a < b\n• second"


def test_the_warnings_of_the_route_comparison_have_a_message_in_both_languages(
    analyzed: MainWindow,
) -> None:
    from mrfoundry.analysis.feeding_convergence import (
        FEEDING_DEFICIT_CHANGE_ACROSS_GAP_QUANTITY,
        FEEDING_DEFICIT_CHANGE_QUANTITY,
        FEEDING_FED_ON_ONE_GRID_QUANTITY,
        FEEDING_GAP_ON_ONE_GRID_QUANTITY,
        FEEDING_ROUTES_UNCHECKED_QUANTITY,
    )
    from mrfoundry.project import AnalysisWarning

    warnings = [
        AnalysisWarning(code="out_of_range", quantity=quantity, value=value, message="raw")
        for quantity, value in (
            (FEEDING_DEFICIT_CHANGE_QUANTITY, 0.0125),
            (FEEDING_DEFICIT_CHANGE_ACROSS_GAP_QUANTITY, 0.0075),
            (FEEDING_FED_ON_ONE_GRID_QUANTITY, 0.004),
            (FEEDING_GAP_ON_ONE_GRID_QUANTITY, 0.0002),
            (FEEDING_ROUTES_UNCHECKED_QUANTITY, 3.0),
        )
    ]
    message = analyzed.field_panel.warning_message
    changed, across, one_grid, gap, unchecked = map(message, warnings)
    assert "feeding route of a zone changes by 12.5 mm, more than" in changed
    assert "Plan for at least the larger deficit, or check on a finer grid." in changed
    assert "changes by 7.5 mm between the two voxel spacings" in across
    assert "padding does not close a gap" in across
    assert "larger deficit" not in across
    assert one_grid.startswith("A feeding zone is fed at one voxel spacing and unfed at the other.")
    assert "a gap between two separate bodies that only one of the grids joins" in gap
    assert "was not checked (zones: 3)" in unchecked

    analyzed.set_language("pl")
    changed, across, one_grid, gap, unchecked = map(message, warnings)
    assert "drodze zasilania strefy zmienia się o 12,5 mm" in changed
    assert "zmienia się między dwoma rozmiarami woksela o 7,5 mm" in across
    assert one_grid.startswith("Strefa zasilania jest zasilana przy jednym rozmiarze woksela")
    assert "które łączy tylko jedna z siatek" in gap
    assert "(strefy: 3)" in unchecked


def test_the_convergence_part_names_the_hot_spots_of_each_grid(window: MainWindow) -> None:
    from types import SimpleNamespace

    from mrfoundry.analysis.hot_spots import (
        HOT_SPOT_UNDECIDED_VOLUME_QUANTITY,
        HOT_SPOT_UNDECIDED_ZONES_QUANTITY,
    )

    def grid(*warned: int) -> Any:
        own = _own_warning(HOT_SPOT_UNDECIDED_VOLUME_QUANTITY, 0.3)
        spots = tuple(
            SimpleNamespace(
                zone=n, position_m=(0.0, 0.0, 0.0), warnings=(own,) if n in warned else ()
            )
            for n in range(1, 10)
        )
        return SimpleNamespace(
            hot_spots=spots,
            warnings=(_own_warning(HOT_SPOT_UNDECIDED_ZONES_QUANTITY, 0.3),),
            field=SimpleNamespace(grid=SimpleNamespace(spacing_m=(0.002, 0.002, 0.002))),
        )

    coarse, fine = grid(1, 2, 3, 4, 5), grid(2, 4, 6, 7, 9)
    step = SimpleNamespace(warnings=())
    result: Any = SimpleNamespace(
        coarse=coarse,
        fine=fine,
        study=SimpleNamespace(coarse=step, fine=step),
        comparison=SimpleNamespace(unmatched_coarse=(), unmatched_fine=(), matches=(), necks=()),
    )
    subjects = _panel(window)._convergence_subjects(result)
    assert subjects[id(coarse.warnings[0])] == "Hot spots 1, 2, 3, 4, 5 at h"
    assert subjects[id(fine.warnings[0])] == "Hot spots 2, 4, 6, 7, 9 at h/2"


@pytest.mark.parametrize(
    ("language", "thick", "undecided", "walls", "gaps"),
    [
        (
            "en",
            "a modulus up to 57 % higher",
            "Up to 24.3 % of the volume of many feeding zones",
            "it is up to 98 % higher than V/A",
            "each is lower by its share, by up to 45.1 %.",
        ),
        (
            "pl",
            "moduł większy nawet o 57 %",
            "24,3 % objętości wielu stref",
            "jest on większy od V/A nawet o 98 %",
            "każdy jest mniejszy o jej udział, nawet o 45,1 %.",
        ),
    ],
)
def test_the_texts_for_many_zones_have_the_largest_value(
    window: MainWindow, language: str, thick: str, undecided: str, walls: str, gaps: str
) -> None:
    from mrfoundry.analysis.hot_spots import HOT_SPOT_UNDECIDED_ZONES_QUANTITY
    from mrfoundry.analysis.modulus import (
        MODULUS_CONTACT_GAPS_ZONES_QUANTITY,
        MODULUS_UNRESOLVED_WALLS_ZONES_QUANTITY,
    )
    from mrfoundry.analysis.zone_block import ZONE_BLOCK_ZONES_QUANTITY
    from mrfoundry.project import AnalysisWarning

    window.set_language(language)
    for quantity, value, expected in (
        (ZONE_BLOCK_ZONES_QUANTITY, 0.57, thick),
        (HOT_SPOT_UNDECIDED_ZONES_QUANTITY, 0.243, undecided),
        (MODULUS_UNRESOLVED_WALLS_ZONES_QUANTITY, 0.98, walls),
        (MODULUS_CONTACT_GAPS_ZONES_QUANTITY, 0.451, gaps),
    ):
        warning = AnalysisWarning(
            code="out_of_range", quantity=quantity, value=value, message="raw"
        )
        text = window.field_panel.warning_message(warning)
        assert expected in text


@pytest.mark.parametrize(
    ("language", "expected", "too_large"),
    [
        ("en", "so these zones have no cooling area and no modulus.", "too large"),
        ("pl", "więc te strefy nie mają powierzchni oddawania ciepła ani modułu.", "za duże"),
    ],
)
def test_zones_with_all_their_surface_in_gaps_have_no_modulus_that_is_too_large(
    window: MainWindow, language: str, expected: str, too_large: str
) -> None:
    from mrfoundry.analysis.modulus import MODULUS_CONTACT_GAPS_ZONES_QUANTITY
    from mrfoundry.project import AnalysisWarning

    window.set_language(language)
    warning = AnalysisWarning(
        code="low_confidence",
        quantity=MODULUS_CONTACT_GAPS_ZONES_QUANTITY,
        value=1.0,
        message="raw",
    )
    text = window.field_panel.warning_message(warning)
    assert expected in text
    assert too_large not in text
    assert "%" not in text


def test_two_necks_with_the_same_radius_are_listed_with_their_zones(window: MainWindow) -> None:
    # Issue #2599: both necks exist only at h/2 and had the same sentence, listed once.
    panel = _zones_of(window, _WEBS, 6.0)
    assert panel.necks_label.text() == "Necks: no two zones touch."
    _wait_for_job(window, window.check_hot_spot_convergence())
    result = panel.convergence
    assert result is not None
    necks = result.comparison.necks
    assert [neck.fine_zones for neck in necks] == [(1, 2), (1, 3)]
    assert necks[0].fine_radius_m == necks[1].fine_radius_m
    for language, subject, sentence in (
        (
            "en",
            "Neck between zones {} and {} at h/2 (zones {} and {} at h): ",
            "A neck with a radius of 1 mm found at one voxel spacing",
        ),
        (
            "pl",
            "Przewężenie między strefami {} i {} przy h/2 (strefy {} i {} przy h): ",
            "Przewężenie o promieniu 1 mm",
        ),
    ):
        window.set_language(language)
        items = [i for i in _warning_items(panel.convergence_label.text()) if sentence in i]
        assert len(items) == 2
        for neck, item in zip(necks, items, strict=True):
            assert item.startswith(subject.format(*neck.fine_zones, *neck.coarse_zones) + sentence)


def test_the_subject_of_a_neck_warning_follows_the_grid_and_the_way(analyzed: MainWindow) -> None:
    from mrfoundry.analysis.hot_spot_convergence import (
        NECK_RADIUS_CHANGE_QUANTITY,
        NECK_UNMATCHED_QUANTITY,
    )
    from mrfoundry.core.validity import RuleWarning, WarningCode

    _find(analyzed)
    panel = _panel(analyzed)
    _wait_for_job(analyzed, analyzed.check_hot_spot_convergence())
    result = panel.convergence
    assert result is not None
    (shown,) = result.comparison.necks

    def warning(quantity: str) -> RuleWarning:
        return RuleWarning(
            code=WarningCode.OUT_OF_RANGE, quantity=quantity, value=0.002, message="raw"
        )

    neck = replace(shown, coarse_zones=(1, 2), fine_zones=(3, 4), coarse_radius_m=0.004)
    neck = replace(neck, coarse_way_m=0.004, fine_radius_m=0.006, fine_way_m=0.006)
    changed = replace(neck, warning=warning(NECK_RADIUS_CHANGE_QUANTITY))
    necks = (
        changed,
        # At h/2 the way between the zones leads through another zone.
        replace(changed, fine_radius_m=None, warning=warning(NECK_RADIUS_CHANGE_QUANTITY)),
        replace(
            neck, coarse_radius_m=None, coarse_way_m=0.0, warning=warning(NECK_UNMATCHED_QUANTITY)
        ),
        replace(neck, fine_radius_m=None, fine_way_m=0.0, warning=warning(NECK_UNMATCHED_QUANTITY)),
    )
    warnings = tuple(n.warning for n in necks if n.warning is not None)
    panel.set_convergence(
        replace(result, comparison=replace(result.comparison, necks=necks, warnings=warnings))
    )
    at_h, at_h_half = "zones 1 and 2 at h", "zones 3 and 4 at h/2"
    way = "Narrowest neck on the widest way between"
    assert [item.split(": ")[0] for item in _warning_items(panel.convergence_label.text())] == [
        f"Neck between {at_h} ({at_h_half})",
        f"{way} {at_h} ({at_h_half})",
        f"Neck between {at_h_half} ({at_h})",
        f"Neck between {at_h} ({at_h_half})",
    ]
    analyzed.set_language("pl")
    polish = _warning_items(panel.convergence_label.text())
    assert polish[1].startswith(
        "Najwęższe przewężenie na najszerszej drodze między strefami 1 i 2 przy h "
        "(strefy 3 i 4 przy h/2): "
    )


def _neck_cells(panel: FeedingZonePanel, row: int) -> list[str]:
    items = [panel.neck_table.item(row, c) for c in range(panel.neck_table.columnCount())]
    return [item.text() for item in items if item is not None]


def test_the_neck_table_shows_the_uncertainty_of_the_command(analyzed: MainWindow) -> None:
    from mrfoundry.app.cli_hot_spots import _uncertainty

    _find(analyzed)
    panel = _panel(analyzed)
    result = panel.analysis
    assert result is not None
    (neck,) = result.necks
    assert neck.connection_shown
    thin = replace(
        neck,
        neck_radius_m=0.002,
        neck_radius_uncertainty_m=0.002,
        neck_radius_uncertainty_above_m=0.0051961524,
    )
    bare = replace(neck, neck_radius_uncertainty_m=None, neck_radius_uncertainty_above_m=None)
    panel.set_analysis(replace(result, necks=(neck, thin, bare)))

    assert _neck_cells(panel, 0)[-1] == ""
    for row, shown in enumerate((neck, thin)):
        _a, _b, _radius, below, above, _note = _neck_cells(panel, row)
        assert f"up to {below} mm smaller or {above} mm larger" in _uncertainty(shown)
    cannot_tell = "The grid cannot tell whether the zones are connected here"
    assert _neck_cells(panel, 1) == ["1", "2", "2", "2", "5.196", cannot_tell]
    assert _neck_cells(panel, 2)[3:] == [
        "—",
        "—",
        "Uncertainty not known: the distances were not measured to the surface",
    ]

    note = panel.neck_table.columnCount() - 1
    assert panel.neck_table.columnWidth(note) >= panel.neck_table.sizeHintForColumn(note)

    analyzed.set_language("pl")
    assert _neck_cells(panel, 1)[3:] == [
        "2",
        "5,196",
        "Siatka nie pozwala stwierdzić, czy strefy są tu połączone",
    ]
    assert _neck_cells(panel, 2)[-1].startswith("Niepewność nie jest znana")


def test_the_tool_tip_of_the_volume_fits_every_way_to_take_it(analyzed: MainWindow) -> None:
    panel = _panel(analyzed)
    header = panel.zone_table.horizontalHeaderItem(5)
    assert header is not None
    assert header.text() == "V (cm³)"
    assert header.toolTip().startswith(
        "Volume of the zone, exact, estimated in part or counted in whole voxels"
    )


def _cells(table: Any) -> list[list[str]]:
    return [
        [table.item(row, column).text() for column in range(table.columnCount())]
        for row in range(table.rowCount())
    ]


def _command_lines(project: Path, capsys: pytest.CaptureFixture[str], *options: str) -> list[str]:
    """What ``mrf hot-spots`` prints on stdout for the saved ``project``."""
    from mrfoundry.app import cli

    capsys.readouterr()
    assert cli.main(["hot-spots", str(project), *options]) == cli.EXIT_OK
    return capsys.readouterr().out.splitlines()


_THREE_BLOCKS = (
    ((0.0, 0.0, 0.0), (0.06, 0.06, 0.06)),
    ((0.06, 0.02, 0.02), (0.12, 0.04, 0.04)),
    ((0.12, 0.0, 0.0), (0.16, 0.04, 0.04)),
    ((0.16, 0.011, 0.011), (0.2, 0.029, 0.029)),
    ((0.2, 0.0, 0.0), (0.25, 0.05, 0.05)),
)
"""Meters. Three blocks in a row joined by two bars: three zones, two necks."""


def test_radii_and_compared_necks_have_the_numbers_of_the_command(
    window: MainWindow, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Issue #3078: also when the check finds no difference, in both languages."""
    _project_of(window, tmp_path, _THREE_BLOCKS, 4.5)
    _find(window)
    panel = _panel(window)
    assert panel.neck_comparison_label.isHidden()
    assert panel.neck_comparison_table.isHidden()
    _wait_for_job(window, window.check_hot_spot_convergence())
    assert panel.convergence is not None
    assert panel.convergence.comparison.agrees

    out = _command_lines(tmp_path / "model.mrcast", capsys, "--convergence")
    (radii,) = [line for line in out if line.startswith("radii: ")]
    larger = re.search(r"up to (\S+) mm larger than r", radii)
    assert larger is not None
    matches = [
        re.fullmatch(
            r"neck match: zones (\S+) at h = zones (\S+) at h/2: radius (\S+) -> (\S+) mm, "
            r"change (\S+) mm \(limit (\S+) mm\), true radius .*",
            line,
        )
        for line in out
        if line.startswith("neck match: ")
    ]
    printed = [list(match.groups()) for match in matches if match is not None]
    assert len(printed) == len(matches) == 2

    for language, point, header, verdict in (
        ("en", ".", "Larger by up to (mm)", "agrees"),
        ("pl", ",", "Większy o najwyżej (mm)", "zgodne"),
    ):
        window.set_language(language)
        item = panel.zone_table.horizontalHeaderItem(3)
        assert item is not None
        assert item.text() == header
        shown = larger[1].replace(".", point)
        assert [row[3] for row in _cells(panel.zone_table)] == [shown] * 3
        assert panel.radius_note_label.isHidden()
        assert _cells(panel.neck_comparison_table) == [
            [*zones, *(number.replace(".", point) for number in numbers), verdict, ""]
            for *zones, numbers in ((a, b, rest) for a, b, *rest in printed)
        ]
    assert not panel.neck_comparison_label.isHidden()
    assert not panel.neck_comparison_table.isHidden()
    assert panel.neck_comparison_label.text().startswith("Przewężenia przy h i h/2 (")

    _find(window)  # new zones drop the check with its necks
    assert panel.neck_comparison_label.isHidden()
    assert panel.neck_comparison_table.isHidden()


def test_a_compared_neck_says_what_its_numbers_do_not(analyzed: MainWindow) -> None:
    from mrfoundry.app.cli_hot_spots import _neck_comparison_line

    _find(analyzed)
    panel = _panel(analyzed)
    _wait_for_job(analyzed, analyzed.check_hot_spot_convergence())
    result = panel.convergence
    assert result is not None
    (found,) = result.comparison.necks
    neck = replace(
        found,
        coarse_zones=(1, 2),
        fine_zones=(3, 4),
        coarse_radius_m=0.004,
        coarse_way_m=0.004,
        fine_radius_m=0.0065,
        fine_way_m=0.0065,
        limit_m=0.003,
    )
    necks = (
        neck,
        replace(neck, limit_m=0.002),
        replace(neck, fine_radius_m=None),  # at h/2 the way leads through another zone
        replace(neck, coarse_radius_m=None, coarse_way_m=0.0),
        replace(neck, limit_m=None, coarse_range_m=None, fine_range_m=None),
    )
    panel.set_convergence(replace(result, comparison=replace(result.comparison, necks=necks)))
    table = panel.neck_comparison_table
    start = ["1-2", "3-4", "4"]
    assert _cells(table) == [
        [*start, "6.5", "2.5", "3", "agrees", ""],
        [*start, "6.5", "2.5", "2", "differs", ""],
        [
            *start,
            "—",
            "2.5",
            "3",
            "agrees",
            "Widest way between the zones: 4 mm at h, 6.5 mm at h/2.",
        ],
        ["1-2", "3-4", "—", "6.5", "6.5", "—", "differs", "Joined on one grid only."],
        [*start, "6.5", "2.5", "—", "not checked", "No limit is known."],
    ]
    for shown, row in zip(necks, _cells(table), strict=True):
        line = _neck_comparison_line(shown)
        assert f"change {row[4]} mm" in line
        assert (f"(limit {row[5]} mm)" in line) is (row[5] != "—")
    note = table.columnCount() - 1
    assert table.columnWidth(note) >= table.sizeHintForColumn(note)  # not cut off

    analyzed.set_language("pl")
    assert [row[-2:] for row in _cells(table)] == [
        ["zgodne", ""],
        ["różne", ""],
        ["zgodne", "Najszersza droga między strefami: 4 mm przy h, 6,5 mm przy h/2."],
        ["różne", "Połączone tylko na jednej siatce."],
        ["nie sprawdzono", "Granica nie jest znana."],
    ]

    panel.set_convergence(replace(result, comparison=replace(result.comparison, necks=())))
    assert not panel.convergence_label.isHidden()
    assert panel.neck_comparison_label.isHidden()
    assert table.isHidden()


def test_many_compared_necks_scroll_in_their_own_table(analyzed: MainWindow) -> None:
    from PySide6.QtWidgets import QApplication

    _find(analyzed)
    panel = _panel(analyzed)
    _wait_for_job(analyzed, analyzed.check_hot_spot_convergence())
    result = panel.convergence
    assert result is not None
    QApplication.processEvents()
    table = panel.neck_comparison_table
    height = table.sizeHint().height(), table.minimumHeight()
    text = panel.convergence_text()
    necks = result.comparison.necks * 200
    panel.set_convergence(replace(result, comparison=replace(result.comparison, necks=necks)))
    QApplication.processEvents()
    assert table.rowCount() == 200
    assert (table.sizeHint().height(), table.minimumHeight()) == height
    assert panel.convergence_text() == text


def test_the_uncertainty_of_r_is_unknown_without_distances_to_the_surface(
    analyzed: MainWindow,
) -> None:
    from mrfoundry.analysis.edt_field import DistanceReference

    panel = _panel(analyzed)
    assert panel.radius_note_label.isHidden()  # no zones yet
    _find(analyzed)
    result = panel.analysis
    assert result is not None
    bare = replace(result.hot_spots.field, reference=DistanceReference.OUTSIDE_VOXEL_CENTER)
    panel.set_analysis(replace(result, hot_spots=replace(result.hot_spots, field=bare)))
    for language, text in (
        ("en", "Uncertainty of r not known: the distances were not measured to the surface."),
        ("pl", "Niepewność r nie jest znana: odległości nie zmierzono do powierzchni."),
    ):
        analyzed.set_language(language)
        assert [row[3] for row in _cells(panel.zone_table)] == ["—", "—"]
        assert not panel.radius_note_label.isHidden()
        assert panel.radius_note_label.text() == text
    panel.set_analysis(result)
    assert panel.radius_note_label.isHidden()
