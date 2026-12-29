"""``side_panel``: the scroll area that sizes itself to the wrapped body of a dock."""

import time
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
import trimesh
from PySide6.QtCore import QSettings, Qt
from PySide6.QtWidgets import QApplication, QDockWidget, QLabel, QScrollArea, QVBoxLayout, QWidget

from mrfoundry.app.analysis_resolution import AUTOMATIC, AnalysisResolution
from mrfoundry.app.main import create_main_window
from mrfoundry.app.main_window import MainWindow
from mrfoundry.app.main_window_gating import show_gating_inputs, show_gating_result
from mrfoundry.app.side_panel import BodyScrollArea, fit_width_to_body, set_scrollable_body

pytestmark = [pytest.mark.gui, pytest.mark.usefixtures("child_jobs_in_thread")]

_JOB_TIMEOUT_S = 120.0
_POLL_INTERVAL_S = 0.001
_SETTLE_PASSES = 10
"""Event-loop passes after which the dock layout has its final sizes."""
_WINDOW_SIZE_PX = (1280, 800)
"""Width and height of a window with room for all lines of the Distance field panel."""
_COARSE_SPACING_MM = 10.0
"""Voxel spacing that leaves only three voxels across the 30 mm of the block."""


@pytest.fixture(autouse=True)
def _app(qapp: QApplication) -> QApplication:
    return qapp


def _body(text: str) -> QWidget:
    body = QWidget()
    layout = QVBoxLayout(body)
    label = QLabel(text)
    label.setWordWrap(True)
    layout.addWidget(label)
    return body


def test_set_scrollable_body_wraps_the_body_in_a_vertical_scroll_area() -> None:
    dock = QDockWidget()
    dock.setObjectName("panel")
    body = _body("some text")
    area = set_scrollable_body(dock, body)

    assert isinstance(area, BodyScrollArea)
    assert dock.widget() is area
    assert area.widget() is body
    assert area.objectName() == "panelScrollArea"
    assert area.minimumWidth() >= body.minimumSizeHint().width()


def test_size_hint_without_a_body_is_the_plain_scroll_area_hint() -> None:
    area = BodyScrollArea()
    assert area.widget() is None
    assert area.sizeHint() == QScrollArea().sizeHint()


def test_fit_width_without_a_body_does_nothing() -> None:
    area = QScrollArea()
    fit_width_to_body(area)
    assert area.minimumWidth() == 0


def test_size_hint_height_follows_the_width_of_wrapped_text() -> None:
    dock = QDockWidget()
    area = set_scrollable_body(dock, _body("word " * 200))
    area.setMinimumWidth(0)
    area.resize(150, 100)
    narrow = area.sizeHint().height()
    area.resize(1200, 100)
    wide = area.sizeHint().height()
    assert narrow > wide
    assert dock.widget() is area


def test_size_hint_width_is_the_minimum_width_only_when_asked() -> None:
    dock = QDockWidget()
    area = set_scrollable_body(dock, _body("word " * 200))
    preferred = area.sizeHint()
    assert preferred.width() > area.minimumWidth()

    area.prefers_minimum_width = True
    assert area.sizeHint().width() == area.minimumWidth()
    assert area.sizeHint().height() == preferred.height()


def _finish_job(qapp: QApplication, window: MainWindow) -> None:
    deadline = time.monotonic() + _JOB_TIMEOUT_S
    while window.is_busy:
        assert time.monotonic() < deadline, "the background job did not finish"
        qapp.processEvents()
        time.sleep(_POLL_INTERVAL_S)


def _settle(qapp: QApplication) -> None:
    for _ in range(_SETTLE_PASSES):
        qapp.processEvents()


@pytest.fixture(params=["en", "pl"])
def project_window(
    request: pytest.FixtureRequest,
    qapp: QApplication,
    tmp_path: Path,
    dispose_window: Callable[[QApplication, MainWindow], None],
) -> Iterator[MainWindow]:
    """A shown window with an open project and no analysis yet, in English and in Polish.

    It has no 3D view, so it can be shown on every CI runner; the docks are laid out the
    same way. The left docks are hidden, which leaves the right dock area room to grow, also
    on a small screen or with a large font.
    """
    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    window = create_main_window(qapp, settings, language=request.param, view_3d=False)
    try:
        window.show()
        model = tmp_path / "block.stl"
        trimesh.creation.box(extents=[60.0, 40.0, 30.0]).export(model, file_type="stl")
        assert window.create_project(model, "mm", tmp_path / "block.mrcast")
        _finish_job(qapp, window)
        window.project_panel.hide()
        window.parting_plane_panel.hide()
        window.workflow_steps_panel.hide()
        _settle(qapp)
        yield window
    finally:
        # Translators are installed application-wide: leave the next test in English.
        window.set_language("en")
        dispose_window(qapp, window)


def _show_an_analysis(
    qapp: QApplication, window: MainWindow, resolution: AnalysisResolution = AUTOMATIC
) -> None:
    assert window.start_analysis(resolution)
    _finish_job(qapp, window)
    _settle(qapp)
    assert window.shown_analysis is not None
    assert window.field_panel.isVisible()


def _preferred_body_width_px(window: MainWindow) -> int:
    body = window.field_panel.scroll_area.widget()
    assert body is not None
    return body.sizeHint().width()


def test_showing_an_analysis_does_not_widen_the_right_dock(
    qapp: QApplication, project_window: MainWindow
) -> None:
    window = project_window
    before_px = window.model_panel.width()
    _show_an_analysis(qapp, window)

    panel = window.field_panel
    # The longest line does not fit, so without wrapping the dock would have to grow.
    needed_px = max(before_px, panel.minimumSizeHint().width())
    assert _preferred_body_width_px(window) > needed_px
    assert panel.width() == window.model_panel.width() == needed_px
    # The text wraps: every line fits in the label at the width it got.
    label = panel.info_label
    assert label.height() >= label.heightForWidth(label.width())


def test_showing_an_analysis_keeps_the_width_the_user_gave_the_right_dock(
    qapp: QApplication, project_window: MainWindow
) -> None:
    window = project_window
    # A little wider than the minimum, but narrower than the longest line of the panel.
    chosen_px = window.field_panel.scroll_area.minimumWidth() + 20
    window.resizeDocks([window.model_panel], [chosen_px], Qt.Orientation.Horizontal)
    _settle(qapp)
    assert window.model_panel.width() == chosen_px
    _show_an_analysis(qapp, window)

    assert _preferred_body_width_px(window) > chosen_px
    assert window.field_panel.width() == window.model_panel.width() == chosen_px


def test_the_feeding_zones_panel_gets_the_full_width_of_the_bottom_dock(
    qapp: QApplication, project_window: MainWindow
) -> None:
    window = project_window
    _show_an_analysis(qapp, window)
    window.feeding_zone_panel.show()
    _settle(qapp)
    assert window.feeding_zone_panel.width() == window.width()


@pytest.mark.parametrize(
    "in_front",
    [
        "model",
        "inputs",
        "result",
        "inputs, model closed",
        "inputs, model floating",
        "inputs, model on the left",
    ],
)
def test_a_new_field_panel_shows_all_its_lines_below_the_tab_in_front(
    qapp: QApplication, project_window: MainWindow, in_front: str
) -> None:
    """A panel behind another tab keeps an old height, which is not that of the column."""
    window = project_window
    window.resize(*_WINDOW_SIZE_PX)
    _settle(qapp)
    above: QDockWidget = window.model_panel
    if in_front.startswith("inputs"):
        show_gating_inputs(window)
        above = window.gating_input_panel
    elif in_front == "result":
        show_gating_result(window)
        above = window.gating_result_panel
    if in_front.endswith("model closed"):
        window.model_panel.hide()
    elif in_front.endswith("model floating"):
        window.model_panel.setFloating(True)
        window.model_panel.move(0, 0)  # its position on the screen is also one in the window
    elif in_front.endswith("model on the left"):
        window.addDockWidget(Qt.DockWidgetArea.LeftDockWidgetArea, window.model_panel)
    _settle(qapp)
    # Too coarse for the block, so the panel also has the warning about too few voxels.
    _show_an_analysis(qapp, window, AnalysisResolution(spacing_mm=_COARSE_SPACING_MM))

    panel = window.field_panel
    assert window.shown_analysis is not None
    assert window.shown_analysis.warnings
    assert above.geometry().bottom() < panel.geometry().top()
    assert panel.height() >= panel.sizeHint().height()
    assert panel.scroll_area.verticalScrollBar().maximum() == 0
