"""TimeSeriesView: playback of synthetic frames, driven by a stub plotter (no OpenGL).

The tests of the legend in a narrow 3D view use the real one of the main window, because
the text sizes depend on its size.

The frames are synthetic: frame ``n`` has the value ``n`` in every voxel inside the solid,
and NaN outside, except where a test says otherwise.
"""

from __future__ import annotations

import itertools
import os
import sys
import time
from collections.abc import Callable, Iterator
from typing import TYPE_CHECKING, Any, cast

import numpy as np
import pytest
import pyvista as pv

from mrfoundry.mesh import VoxelGrid

if TYPE_CHECKING:
    from PySide6.QtWidgets import QApplication, QMainWindow, QWidget
    from pyvistaqt import QtInteractor

    from mrfoundry.app.main_window import View3D
    from mrfoundry.app.time_series_view import InMemoryTimeSeries, TimeSeriesView

pytestmark = pytest.mark.gui

_SHAPE = (3, 2, 2)
_SPACING_M = (0.01, 0.01, 0.01)


def _grid() -> VoxelGrid:
    # Not symmetric: C and Fortran order of the mask pick different voxels.
    mask = np.ones(_SHAPE, dtype=bool)
    mask[1, 0, 0] = False
    mask[2, 1, 0] = False
    return VoxelGrid(mask=mask, origin_m=(0.0, 0.0, 0.0), spacing_m=_SPACING_M)


def _series(count: int) -> InMemoryTimeSeries:
    from mrfoundry.app.time_series_view import InMemoryTimeSeries

    grid = _grid()
    frames = [np.where(grid.mask, float(n), np.nan) for n in range(count)]
    return InMemoryTimeSeries(
        quantity="fill_fraction",
        unit="1",
        grid=grid,
        times_s=[0.5 * n for n in range(count)],
        frames=frames,
    )


class _StubActor:
    def __init__(self) -> None:
        self.visible = True

    def SetVisibility(self, visible: bool) -> None:
        self.visible = visible


class _StubRenderer:
    """The renderer calls of the legend labels, recorded."""

    def __init__(self) -> None:
        self.actors: list[Any] = []
        self.camera: Any = pv.Camera()  # type: ignore[no-untyped-call]
        self.camera.position = (1.0, 1.0, 1.0)
        self.observers: dict[int, Callable[[object, str], None]] = {}

    def GetActiveCamera(self) -> Any:
        return self.camera

    def AddObserver(self, event: str, function: Callable[[object, str], None]) -> int:
        assert event == "StartEvent"
        self.observers[len(self.observers) + 1] = function
        return len(self.observers)

    def RemoveObserver(self, tag: int) -> None:
        del self.observers[tag]

    def add_actor(self, actor: Any, **_kwargs: Any) -> None:
        self.actors.append(actor)

    def remove_actor(self, actor: Any, **_kwargs: Any) -> None:
        self.actors.remove(actor)


class _StubPlotter:
    """The plotter calls TimeSeriesView makes, recorded instead of rendered."""

    def __init__(self) -> None:
        self.meshes: list[tuple[Any, dict[str, Any], _StubActor]] = []
        self.removed: list[_StubActor] = []
        self.bars: dict[str, Any] = {}
        self.renderer = _StubRenderer()
        self.removed_bars: list[str] = []
        self.render_count = 0

    def add_mesh(self, mesh: Any, **kwargs: Any) -> _StubActor:
        actor = _StubActor()
        self.meshes.append((mesh, kwargs, actor))
        from vtkmodules.vtkRenderingAnnotation import vtkScalarBarActor

        if "scalar_bar_args" not in kwargs:
            assert not kwargs.get("show_scalar_bar", False)
            return actor
        if kwargs["show_scalar_bar"]:
            self.bars[kwargs["scalar_bar_args"]["title"]] = vtkScalarBarActor()
        return actor

    def remove_actor(self, actor: _StubActor, **_kwargs: Any) -> bool:
        self.removed.append(actor)
        return True

    def remove_scalar_bar(self, title: str, **_kwargs: Any) -> None:
        self.removed_bars.append(title)
        del self.bars[title]

    def render(self) -> None:
        for before_render in list(self.renderer.observers.values()):
            before_render(self.renderer, "StartEvent")
        self.render_count += 1

    def isVisible(self) -> bool:
        """Not shown: it has no size to fit the legend to."""
        return False

    def installEventFilter(self, _watcher: object) -> None:
        pass

    def removeEventFilter(self, _watcher: object) -> None:
        pass

    @property
    def scalar_bars(self) -> _StubPlotter:
        """pyvista's ``ScalarBars``: membership by title and ``remove_scalar_bar``."""
        return self

    def __contains__(self, title: object) -> bool:
        return title in self.bars

    def __getitem__(self, title: str) -> Any:
        return self.bars[title]


def mesh_cell_count(plotter: _StubPlotter) -> int:
    return int(plotter.meshes[0][0].n_cells)


def _view(source: Any, plotter: _StubPlotter | None = None) -> tuple[TimeSeriesView, _StubPlotter]:
    from mrfoundry.app.time_series_view import TimeSeriesView

    stub = plotter if plotter is not None else _StubPlotter()
    return TimeSeriesView(source, cast("QtInteractor", stub)), stub


# -- source --------------------------------------------------------------------------


def test_in_memory_series_is_a_time_series_source(qapp: QApplication) -> None:
    from mrfoundry.app.time_series_view import TimeSeriesSource

    series = _series(3)
    assert isinstance(series, TimeSeriesSource)
    assert series.frame_count == 3
    assert series.frame_time_s(2) == pytest.approx(1.0)
    assert series.frame_values(1).shape == _SHAPE
    assert not series.frame_values(1).flags.writeable


@pytest.mark.parametrize(
    ("times_s", "frame_count", "message"),
    [
        ([0.0, 1.0], 3, "2 times but 3 frames"),
        ([0.0, 1.0, 1.0], 3, "must increase"),
        ([0.0, float("nan"), 2.0], 3, "must be finite"),
    ],
)
def test_in_memory_series_rejects_bad_times(
    qapp: QApplication, times_s: list[float], frame_count: int, message: str
) -> None:
    from mrfoundry.app.time_series_view import InMemoryTimeSeries

    frames = [np.zeros(_SHAPE) for _ in range(frame_count)]
    with pytest.raises(ValueError, match=message):
        InMemoryTimeSeries("t", "K", _grid(), times_s, frames)


def test_in_memory_series_rejects_a_frame_of_another_shape(qapp: QApplication) -> None:
    from mrfoundry.app.time_series_view import InMemoryTimeSeries

    with pytest.raises(ValueError, match="frame 0 has shape"):
        InMemoryTimeSeries("t", "K", _grid(), [0.0], [np.zeros((2, 2, 2))])


# -- slider and frame index ----------------------------------------------------------


def test_slider_and_frame_index_stay_in_sync(qapp: QApplication) -> None:
    view, _ = _view(_series(4))
    assert view.slider.minimum() == 1
    assert view.slider.maximum() == 4
    shown: list[int] = []
    view.frame_changed.connect(shown.append)

    view.slider.setValue(3)
    assert view.frame_index == 2
    view.set_frame(1)
    assert view.slider.value() == 2
    view.set_frame(99)
    assert view.frame_index == 3
    assert shown == [2, 1, 3]


def test_the_time_label_follows_the_frame(qapp: QApplication) -> None:
    view, _ = _view(_series(4))
    assert view.time_label.text() == "Frame 1 of 4, t = 0 s"
    view.set_frame(3)
    assert view.time_label.text() == "Frame 4 of 4, t = 1.5 s"
    view.decimal_point = lambda: ","
    view.retranslate_ui()
    assert view.time_label.text() == "Frame 4 of 4, t = 1,5 s"


def test_the_drawn_values_follow_the_frame(qapp: QApplication) -> None:
    view, plotter = _view(_series(3))
    assert len(plotter.meshes) == 1
    mesh, _, _ = plotter.meshes[0]
    assert mesh.n_cells == int(_grid().mask.sum())
    values = view.shown_values()
    assert values is not None
    assert np.all(values == 0.0)

    view.set_frame(2)
    values = view.shown_values()
    assert values is not None
    assert np.all(values == 2.0)
    # The actor is reused: no second mesh per frame.
    assert len(plotter.meshes) == 1


def test_values_follow_the_vtk_cell_order(qapp: QApplication) -> None:
    from mrfoundry.app.time_series_view import InMemoryTimeSeries

    grid = _grid()
    values = np.arange(np.prod(_SHAPE), dtype=np.float64).reshape(_SHAPE)
    view, plotter = _view(InMemoryTimeSeries("t", "K", grid, [0.0], [values]))
    assert mesh_cell_count(plotter) == int(grid.mask.sum())
    mesh, _, _ = plotter.meshes[0]
    centers = mesh.cell_centers().points
    indices = np.floor(centers / np.array(_SPACING_M)).astype(int)
    shown = view.shown_values()
    assert shown is not None
    # Every drawn cell is a voxel inside the solid, with that voxel's value.
    assert grid.mask[indices[:, 0], indices[:, 1], indices[:, 2]].all()
    expected = values[indices[:, 0], indices[:, 1], indices[:, 2]]
    np.testing.assert_array_equal(shown, expected)


# -- play, pause and speed -----------------------------------------------------------


def test_play_advances_frames_and_stops_at_the_last(qapp: QApplication) -> None:
    view, _ = _view(_series(3))
    view.play_button.click()
    assert view.is_playing
    assert view.play_button.text() == "&Pause"

    view.timer.timeout.emit()
    assert view.frame_index == 1
    assert view.is_playing
    view.timer.timeout.emit()
    assert view.frame_index == 2
    assert not view.is_playing
    assert view.play_button.text() == "&Play"


def test_play_at_the_last_frame_starts_again_from_the_first(qapp: QApplication) -> None:
    view, _ = _view(_series(3))
    view.set_frame(2)
    view.play()
    assert view.frame_index == 0
    assert view.is_playing
    view.pause()


def test_play_with_the_real_timer_reaches_the_last_frame(qapp: QApplication) -> None:
    view, _ = _view(_series(3))
    view.timer.setInterval(1)
    view.play()
    deadline = time.monotonic() + 5.0
    while view.is_playing and time.monotonic() < deadline:
        qapp.processEvents()
    assert view.frame_index == 2
    assert not view.is_playing


def test_pause_stops(qapp: QApplication) -> None:
    view, _ = _view(_series(5))
    view.play()
    view.timer.timeout.emit()
    view.play_button.click()
    assert not view.is_playing
    assert view.frame_index == 1
    view.pause()
    assert view.frame_index == 1


def test_speed_change_while_playing_keeps_playing(qapp: QApplication) -> None:
    view, _ = _view(_series(4))
    view.play()
    view.speed_combo.setCurrentIndex(0)
    assert view.is_playing
    assert view.timer.interval() == 1000
    view.pause()


def test_speed_changes_the_timer_interval(qapp: QApplication) -> None:
    from mrfoundry.app.time_series_view import (
        DEFAULT_FRAMES_PER_SECOND,
        FRAMES_PER_SECOND_CHOICES,
        frame_interval_ms,
    )

    view, _ = _view(_series(3))
    assert view.frames_per_second == DEFAULT_FRAMES_PER_SECOND
    assert view.timer.interval() == 200
    fastest = FRAMES_PER_SECOND_CHOICES.index(max(FRAMES_PER_SECOND_CHOICES))
    view.speed_combo.setCurrentIndex(fastest)
    assert view.frames_per_second == 25
    assert view.timer.interval() == 40
    view.speed_combo.setCurrentIndex(0)
    assert view.timer.interval() == frame_interval_ms(1) == 1000
    assert view.speed_combo.itemText(0) == "1 frames/s"


def test_frame_interval_rejects_a_speed_that_is_not_positive() -> None:
    from mrfoundry.app.time_series_view import frame_interval_ms

    with pytest.raises(ValueError, match="must be positive"):
        frame_interval_ms(0)


# -- screen readers ------------------------------------------------------------------


@pytest.fixture
def accessible(qapp: QApplication) -> Iterator[None]:
    """Accessibility on, as for a screen reader (restored after)."""
    from PySide6.QtGui import QAccessible

    was_active = QAccessible.isActive()
    QAccessible.setActive(True)
    yield
    QAccessible.setActive(was_active)


@pytest.fixture
def shown_player(
    qapp: QApplication, accessible: None, dispose_window: Callable[[QApplication, QWidget], None]
) -> Iterator[TimeSeriesView]:
    """A player of 5 frames in the active window, so that its controls can have the focus."""
    from mrfoundry.app.time_series_view import TimeSeriesView

    view = TimeSeriesView(_series(5))
    view.show()
    view.activateWindow()
    deadline = time.monotonic() + 5.0
    while not view.isActiveWindow() and time.monotonic() < deadline:
        qapp.processEvents()
    assert view.isActiveWindow()
    yield view
    view.clear()
    dispose_window(qapp, view)


def _activate_at_once(view: TimeSeriesView) -> None:
    """Make ``view`` the active window for Qt, until Qt processes events again.

    The player asks its controls ``hasFocus()``, which is false while another window is active.
    """
    from PySide6.QtWidgets import QApplication

    with pytest.deprecated_call():  # Qt has no other call that does not wait for the desktop
        QApplication.setActiveWindow(view)


def _read(widget: QWidget) -> tuple[str, str, str]:
    """The name, value and description a screen reader gets for a control."""
    from PySide6.QtGui import QAccessible

    interface = QAccessible.queryAccessibleInterface(widget)
    assert interface is not None
    kinds = (QAccessible.Text.Name, QAccessible.Text.Value, QAccessible.Text.Description)
    name, value, description = (interface.text(kind) for kind in kinds)
    return name, value, description


def test_a_screen_reader_gets_the_shown_frame_and_its_time_after_every_key(
    qapp: QApplication, shown_player: TimeSeriesView
) -> None:
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QAccessible
    from PySide6.QtTest import QTest

    view = shown_player
    assert _read(view.slider) == ("Frame", "1", "Frame 1 of 5, t = 0 s")
    shown: list[int] = []
    view.frame_changed.connect(shown.append)
    view.slider.setFocus()
    for key, number, time_s in (
        (Qt.Key.Key_End, "5", "2"),
        (Qt.Key.Key_Home, "1", "0"),
        (Qt.Key.Key_Right, "2", "0.5"),
    ):
        QTest.keyClick(view.slider, key)
        text = f"Frame {number} of 5, t = {time_s} s"
        assert view.time_label.text() == text
        assert _read(view.slider) == ("Frame", number, text)
    assert shown == [4, 0, 1]

    interface = QAccessible.queryAccessibleInterface(view.slider)
    assert interface is not None
    values = interface.valueInterface()
    assert values is not None
    assert (values.minimumValue(), values.maximumValue()) == (1, 5)


def test_the_slider_is_read_in_the_new_language(qapp: QApplication, accessible: None) -> None:
    from PySide6.QtCore import QTranslator

    from mrfoundry.app.languages import ensure_translation_binary

    view, _ = _view(_series(5))
    view.set_frame(1)
    translator = QTranslator()
    assert translator.load(str(ensure_translation_binary("pl")))
    view.decimal_point = lambda: ","
    qapp.installTranslator(translator)
    try:
        qapp.processEvents()
        assert _read(view.slider) == ("Klatka", "2", "Klatka 2 z 5, t = 0,5 s")
        view.set_frame(4)
        assert _read(view.slider) == ("Klatka", "5", "Klatka 5 z 5, t = 2 s")
    finally:
        qapp.removeTranslator(translator)
    view.decimal_point = lambda: "."
    qapp.processEvents()
    view.retranslate_ui()
    assert _read(view.slider) == ("Frame", "5", "Frame 5 of 5, t = 2 s")


def test_a_player_without_frames_says_so(qapp: QApplication, accessible: None) -> None:
    from mrfoundry.app.time_series_view import InMemoryTimeSeries

    view, _ = _view(InMemoryTimeSeries("t", "K", _grid(), [], []))
    assert _read(view.slider)[2] == "No frames to play."


def test_the_description_of_the_slider_is_quiet_while_playing(
    qapp: QApplication, accessible: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    view, _ = _view(_series(4))
    view.play()
    # Neither the time of another frame nor a new text for every frame.
    tool_tip = view.slider.toolTip()
    assert _read(view.slider) == ("Frame", "1", tool_tip)
    view.timer.timeout.emit()
    assert view.time_label.text() == "Frame 2 of 4, t = 0.5 s"
    assert _read(view.slider) == ("Frame", "2", tool_tip)
    view.pause()
    assert _read(view.slider) == ("Frame", "2", "Frame 2 of 4, t = 0.5 s")

    # The end of the series pauses as well.
    view.play()
    view.timer.timeout.emit()
    view.timer.timeout.emit()
    assert not view.is_playing
    assert _read(view.slider) == ("Frame", "4", "Frame 4 of 4, t = 1.5 s")


def test_the_play_button_has_one_state(qapp: QApplication, accessible: None) -> None:
    from PySide6.QtGui import QAccessible

    view, _ = _view(_series(3))
    interface = QAccessible.queryAccessibleInterface(view.play_button)
    assert interface is not None
    for name in ("Play", "Pause", "Play"):
        assert interface.text(QAccessible.Text.Name) == name
        assert interface.role() == QAccessible.Role.Button
        state = cast("Any", interface.state())
        assert not state.checkable
        assert not state.checked
        view.play_button.click()
    view.pause()


def test_playing_takes_the_focus_from_the_slider(
    qapp: QApplication, shown_player: TimeSeriesView
) -> None:
    view = shown_player
    # The value of a slider with the focus would be read out for every frame.
    # That includes the step from the last frame back to the first.
    view.set_frame(4)
    _activate_at_once(view)
    view.slider.setFocus()
    focused: list[bool] = []
    view.frame_changed.connect(lambda _index: focused.append(view.slider.hasFocus()))
    view.play()
    assert view.frame_index == 0
    assert focused == [False]
    assert view.play_button.hasFocus()
    view.pause()
    # The focus of another control stays.
    view.speed_combo.setFocus()
    view.play()
    assert view.speed_combo.hasFocus()


def test_tab_reaches_the_color_range(qapp: QApplication, shown_player: TimeSeriesView) -> None:
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest

    view = shown_player
    view.speed_combo.setFocus()
    QTest.keyClick(view.speed_combo, Qt.Key.Key_Tab)
    assert view.focusWidget() is view.range_label  # also when another window is active
    assert _read(view.range_label)[0] == "Color range over all frames: 0\u20134 1"


# -- values of the shown frame -------------------------------------------------------


def _solidification_series(quantity: str) -> Any:
    """Three frames of a quantity as the results window shows it, in degrees Celsius or percent."""
    from mrfoundry.app.solidification_results_window import _DisplayedSeries
    from mrfoundry.app.solidification_series import TEMPERATURE, FieldSeries

    grid = _grid()
    start, step = (900.0, -100.0) if quantity == TEMPERATURE else (0.0, 0.25)
    frames = []
    for number in range(3):
        values = start + step * (number + np.arange(grid.mask.size).reshape(_SHAPE) / 8.0)
        frames.append(np.where(grid.mask, values, np.nan))
    unit = "K" if quantity == TEMPERATURE else "1"
    series = FieldSeries(quantity, unit, grid, (0.0, 1.0, 2.0), tuple(frames))
    return _DisplayedSeries(series, lambda name: name)


@pytest.mark.parametrize("with_plotter", [True, False])
@pytest.mark.parametrize(
    ("quantity", "unit"), [("temperature", "\N{DEGREE SIGN}C"), ("solid_fraction", "%")]
)
def test_the_lowest_and_highest_value_follow_the_frame(
    qapp: QApplication, quantity: str, unit: str, with_plotter: bool
) -> None:
    from mrfoundry.app.time_series_view import TimeSeriesView

    source = _solidification_series(quantity)
    view = _view(source)[0] if with_plotter else TimeSeriesView(source)
    texts = []
    for index in (0, 2, 1):
        view.set_frame(index)
        values = source.frame_values(index)[source.grid.mask]
        text = view.frame_values_label.text()
        assert text == (
            f"Metal voxels in this frame: lowest {values.min():.4g} {unit}, "
            f"highest {values.max():.4g} {unit}"
        )
        drawn = view.shown_values()
        assert (drawn is not None) == with_plotter
        if drawn is not None:
            assert (drawn.min(), drawn.max()) == (values.min(), values.max())
        texts.append(text)
    assert len(set(texts)) == 3
    view.clear()


def test_only_known_values_inside_the_solid_count_for_the_frame(qapp: QApplication) -> None:
    from mrfoundry.app.time_series_view import InMemoryTimeSeries

    grid = _grid()
    some = np.where(grid.mask, 300.0, -9999.0)  # outside the solid: not shown
    some[0, 0, 0] = np.nan
    some[0, 1, 0] = np.inf
    some[2, 1, 1] = 310.0
    none = np.where(grid.mask, np.nan, 5.0)
    view, _ = _view(InMemoryTimeSeries("t", "K", grid, [0.0, 1.0], [some, none]))
    label = view.frame_values_label
    assert label.text() == "Metal voxels in this frame: lowest 300 K, highest 310 K"
    view.set_frame(1)
    assert label.text() == "Metal voxels in this frame: no values."


def test_the_values_of_a_frame_have_the_digits_of_the_color_range(qapp: QApplication) -> None:
    from mrfoundry.app.time_series_view import InMemoryTimeSeries

    grid = _grid()
    # Metal at one temperature, up to rounding errors: they are not shown as values.
    plateau = np.full(_SHAPE, 526.85)
    plateau[0, 0, 0] += 5e-13
    assert plateau.min() < plateau.max()
    series = InMemoryTimeSeries("t", "K", grid, [0.0, 1.0], [plateau, np.full(_SHAPE, 300.0)])
    view, _ = _view(series)
    label = view.frame_values_label
    assert view.range_label.text() == "Color range over all frames: 300\u2013526.9 K"
    assert label.text() == "Metal voxels in this frame: lowest 526.9 K, highest 526.9 K"

    # The color range needs more digits here, so the frame gets them too.
    close = np.full(_SHAPE, 700.01)
    close[0, 0, 0] = 700.02
    view, _ = _view(InMemoryTimeSeries("t", "K", grid, [0.0], [close]))
    label = view.frame_values_label
    assert label.text() == "Metal voxels in this frame: lowest 700.01 K, highest 700.02 K"


def test_the_controls_stay_in_place_when_the_text_gets_longer(
    qapp: QApplication, dispose_window: Callable[[QApplication, QWidget], None]
) -> None:
    from PySide6.QtWidgets import QVBoxLayout, QWidget

    from mrfoundry.app.time_series_view import InMemoryTimeSeries, TimeSeriesView

    values = (700.0, 545.8, 700.0)
    frames = [np.full(_SHAPE, value) for value in values]
    view = TimeSeriesView(InMemoryTimeSeries("t", "K", _grid(), [0.0, 1.0, 2.0], frames))
    metrics = view.frame_values_label.fontMetrics()
    short = metrics.horizontalAdvance(view.frame_values_text())
    view.set_frame(1)
    long = metrics.horizontalAdvance(view.frame_values_text())
    assert short < long
    # As in the results window, the player gets only the height that it needs.
    window = QWidget()
    outer = QVBoxLayout(window)
    outer.setContentsMargins(0, 0, 0, 0)
    outer.addWidget(view)
    outer.addStretch(1)
    window.show()
    view_layout = view.layout()
    assert view_layout is not None
    margins = view_layout.contentsMargins()
    # The short text fits on one row, the long one does not.
    window.resize((short + long) // 2 + margins.left() + margins.right(), 400)
    places = []
    for index in range(3):
        view.set_frame(index)
        qapp.processEvents()
        places.append((view.play_button.y(), view.frame_values_label.height()))
    assert len(set(places)) == 1
    assert places[0][1] >= 2 * metrics.height()
    view.clear()
    dispose_window(qapp, window)


def test_a_player_without_frames_has_no_line_of_values(qapp: QApplication) -> None:
    from PySide6.QtCore import Qt

    from mrfoundry.app.time_series_view import InMemoryTimeSeries

    view, _ = _view(InMemoryTimeSeries("t", "K", _grid(), [], []))
    assert view.frame_values_label.text() == ""
    assert not view.frame_values_label.focusPolicy() & Qt.FocusPolicy.TabFocus


def test_tab_reaches_the_values_of_the_frame(
    qapp: QApplication, shown_player: TimeSeriesView
) -> None:
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest

    view = shown_player
    view.set_frame(3)
    view.slider.setFocus()
    QTest.keyClick(view.slider, Qt.Key.Key_Tab)
    assert view.focusWidget() is view.frame_values_label  # also when another window is active
    assert _read(view.frame_values_label)[0] == (
        "Metal voxels in this frame: lowest 3 1, highest 3 1"
    )


def test_playing_takes_the_focus_from_the_values_of_the_frame(
    qapp: QApplication, shown_player: TimeSeriesView
) -> None:
    view = shown_player
    # Its text would be read out for every frame, also for the step back to the first one.
    view.set_frame(4)
    _activate_at_once(view)
    view.frame_values_label.setFocus()
    focused: list[bool] = []
    view.frame_changed.connect(lambda _index: focused.append(view.frame_values_label.hasFocus()))
    view.play()
    assert view.frame_index == 0
    assert focused == [False]
    assert view.play_button.hasFocus()


def test_playing_reads_the_values_of_each_frame_once(qapp: QApplication) -> None:
    series = _series(5)
    reads: list[int] = []

    class Counted:
        def __getattr__(self, name: str) -> Any:
            return getattr(series, name)

        def frame_values(self, index: int) -> Any:
            reads.append(index)
            return series.frame_values(index)

    view, _ = _view(Counted())
    reads.clear()
    view.set_frame(1)
    view.set_frame(2)
    assert reads == [1, 2]  # for drawing; the text needs no values


# -- section -------------------------------------------------------------------------

_CASTING_SHAPE = (6, 5, 7)
_CASTING_ORIGIN_M = (-0.02, 0.1, 0.003)
_CASTING_SPACING_M = (0.01, 0.02, 0.005)


def _casting(*, gaps: bool = False, frame_count: int = 3) -> InMemoryTimeSeries:
    """An invented plate with a riser on one corner; every voxel and frame has its own value."""
    from mrfoundry.app.time_series_view import InMemoryTimeSeries

    mask = np.zeros(_CASTING_SHAPE, dtype=bool)
    mask[:, :, :4] = True
    mask[:3, :2, 4:] = True
    grid = VoxelGrid(mask=mask, origin_m=_CASTING_ORIGIN_M, spacing_m=_CASTING_SPACING_M)
    values = np.arange(mask.size, dtype=np.float64).reshape(mask.shape)
    frames = [np.where(mask, values + 1000.0 * n, np.nan) for n in range(frame_count)]
    if gaps:
        for number, frame in enumerate(frames):
            frame[2 + number % 2, 1:3, 1:3] = np.nan  # inside the metal, elsewhere in each frame
    return InMemoryTimeSeries("t", "K", grid, [float(n) for n in range(frame_count)], frames)


def _assert_section_drawn(view: TimeSeriesView, plotter: _StubPlotter, *, keeps_low: bool) -> None:
    """The drawn faces are those of the kept voxels, each with the value of the source there."""
    section, grid = view.section, view.source.grid
    axis = section.axis
    assert axis is not None
    values = view.source.frame_values(view.frame_index)
    whole, on_section, behind = plotter.meshes[:3]
    assert [actor.visible for _mesh, _kwargs, actor in (whole, on_section, behind)] == [
        False,
        True,
        True,
    ]
    plane = section.layer + int(keeps_low)  # the lattice plane of the section
    known = grid.mask & ~np.isnan(values)
    drawn = np.zeros_like(known)
    for number, (mesh, _kwargs, _actor) in enumerate((on_section, behind)):
        corners = (np.asarray(mesh.points) - grid.origin_m) / grid.spacing_m
        faces = corners.reshape(-1, 4, 3)
        shown = np.asarray(mesh.cell_data["time_series_value"])
        assert len(faces) == len(shown) == mesh.n_cells
        for face, value in zip(faces, shown, strict=True):
            # The voxel that the face belongs to is on the inner side of its normal.
            normal = np.cross(face[1] - face[0], face[2] - face[1])
            voxel = tuple(np.floor(face.mean(axis=0) - 0.5 * normal).astype(int))
            assert known[voxel]
            assert value == values[voxel]
            assert voxel[axis] <= section.layer if keeps_low else voxel[axis] >= section.layer
            on_plane = np.allclose(face[:, axis], plane)
            assert on_plane == (number == 0)
            if number == 0:
                drawn[voxel] = True
    layer = [slice(None)] * 3
    layer[axis] = slice(section.layer, section.layer + 1)
    np.testing.assert_array_equal(drawn[tuple(layer)], known[tuple(layer)])
    stored = values[tuple(layer)][known[tuple(layer)]]
    section_values = view.shown_values()
    assert section_values is not None
    np.testing.assert_array_equal(section_values, stored)


@pytest.mark.parametrize("gaps", [False, True])
@pytest.mark.parametrize("keeps_low", [True, False])
@pytest.mark.parametrize("axis", [0, 1, 2])
def test_a_section_shows_the_stored_values(
    qapp: QApplication, axis: int, keeps_low: bool, gaps: bool
) -> None:
    view, plotter = _view(_casting(gaps=gaps))
    camera = plotter.renderer.camera
    camera.position = (1.0, 1.0, 1.0) if keeps_low else (-1.0, -1.0, -1.0)
    view.section_combo.setCurrentIndex(axis + 1)
    count = _CASTING_SHAPE[axis]
    assert (view.section_slider.minimum(), view.section_slider.maximum()) == (1, count)
    assert view.section.layer == count // 2
    for layer in range(count):  # the first and the last one too
        view.section_slider.setValue(layer + 1)
        assert view.section.layer == layer
        view.set_frame(layer % 3)
        _assert_section_drawn(view, plotter, keeps_low=keeps_low)
    # The color range is the same, and there is no second color bar.
    limits = [kwargs["clim"] for _mesh, kwargs, _actor in plotter.meshes[:3]]
    assert limits == [view.value_range] * 3
    assert len(plotter.bars) == 1
    # Without a section the whole outside is back, with the values of the present frame.
    view.section_combo.setCurrentIndex(0)
    assert [actor.visible for *_, actor in plotter.meshes] == [True, *[False] * 4]
    values = view.source.frame_values(view.frame_index)
    np.testing.assert_array_equal(
        plotter.meshes[0][0].cell_data["time_series_value"],
        values.ravel(order="F")[view.source.grid.mask.ravel(order="F")],
    )


@pytest.mark.parametrize("has_values", [True, False])
@pytest.mark.parametrize("axis", [0, 1, 2])
def test_a_section_of_a_still_picture_shows_the_voxels_without_a_value(
    qapp: QApplication, axis: int, has_values: bool
) -> None:
    from mrfoundry.app.time_series_view import (
        InMemoryTimeSeries,
        Section,
        StillPicture,
        TimeSeriesView,
    )

    casting = _casting(gaps=True, frame_count=1)
    values = casting.frame_values(0) if has_values else np.full(_CASTING_SHAPE, np.nan)
    source = InMemoryTimeSeries("t", "s", casting.grid, [0.0], [values])
    plotter = _StubPlotter()
    still = StillPicture(lambda: "", "red", lambda: "", lambda count, total: f"{count}/{total}")
    view = TimeSeriesView(source, cast("QtInteractor", plotter), still=still)
    assert view.section_combo.isEnabled()
    mask = source.grid.mask
    whole = view.frame_values_label.text()
    for layer in range(_CASTING_SHAPE[axis]):
        view.set_section(Section(axis=axis, layer=layer))
        shown = view.shown_values()
        assert shown is not None
        # Every voxel of the metal in the layer is drawn, also one that was not solid.
        stored = np.take(values, layer, axis=axis)[np.take(mask, layer, axis=axis)]
        np.testing.assert_array_equal(shown, stored)
    for _mesh, kwargs, _actor in plotter.meshes[:3]:
        assert kwargs["nan_color"] == "red"
        assert kwargs.get("nan_opacity", 1.0) == 1.0
    text = view.frame_values_label.text()
    assert text.startswith("Whole metal, not only the section: ") == has_values
    assert text.split(". ")[-1] == whole.split(". ")[-1]


def test_the_section_stays_while_the_player_runs(qapp: QApplication) -> None:
    from mrfoundry.app.time_series_view import Section

    view, plotter = _view(_casting())
    view.set_section(Section(axis=0, layer=1))
    view.play()
    for frame in (1, 2):
        view.timer.timeout.emit()
        assert view.frame_index == frame
        assert view.section == Section(axis=0, layer=1)
        _assert_section_drawn(view, plotter, keeps_low=True)
    assert len(plotter.meshes) == 5  # nothing is added for a frame


def test_the_other_side_is_hidden_when_the_camera_has_passed_the_section(
    qapp: QApplication,
) -> None:
    from mrfoundry.app.time_series_view import Section

    view, plotter = _view(_casting())
    view.set_section(Section(axis=1, layer=2))
    _assert_section_drawn(view, plotter, keeps_low=True)
    plotter.renderer.camera.position = (1.0, -1.0, 1.0)
    plotter.render()
    _assert_section_drawn(view, plotter, keeps_low=False)
    # Pictures from the same side cost no copy of the values.
    drawn = plotter.meshes[1][0].GetMTime()
    plotter.renderer.camera.position = (1.0, -2.0, -1.0)
    plotter.render()
    assert plotter.meshes[1][0].GetMTime() == drawn


def test_a_section_seen_from_its_edge_keeps_its_side_in_another_player(
    qapp: QApplication,
) -> None:
    from mrfoundry.app.time_series_view import Section

    view, plotter = _view(_casting())
    plotter.renderer.camera.position = (1.0, -1.0, 1.0)
    view.set_section(Section(axis=1, layer=2))
    plotter.renderer.camera.position = (1.0, 0.15, 0.0)  # within the layer
    plotter.render()
    _assert_section_drawn(view, plotter, keeps_low=False)
    other, other_plotter = _view(_casting())
    other_plotter.renderer.camera.position = (1.0, 0.15, 0.0)
    other.set_section(view.section)
    _assert_section_drawn(other, other_plotter, keeps_low=False)


def test_a_section_of_one_frame_and_one_layer(qapp: QApplication) -> None:
    from mrfoundry.app.time_series_view import InMemoryTimeSeries

    mask = np.zeros((4, 3, 5), dtype=bool)
    mask[1:3, :, 2] = True  # one layer of metal, not at the edge of the grid
    grid = VoxelGrid(mask=mask, origin_m=(0.0, 0.0, 0.0), spacing_m=_SPACING_M)
    values = np.where(mask, np.arange(60.0).reshape(mask.shape), np.nan)
    view, plotter = _view(InMemoryTimeSeries("t", "K", grid, [0.0], [values]))
    view.section_combo.setCurrentIndex(3)
    assert (view.section_slider.minimum(), view.section_slider.maximum()) == (1, 1)
    assert view.section.layer == 2
    assert view.section_position_label.text() == "Z = 25 mm"
    _assert_section_drawn(view, plotter, keeps_low=True)
    view.section_combo.setCurrentIndex(1)
    assert (view.section_slider.minimum(), view.section_slider.maximum()) == (1, 2)
    _assert_section_drawn(view, plotter, keeps_low=True)


def test_a_frame_without_any_value_has_an_empty_section(qapp: QApplication) -> None:
    from mrfoundry.app.time_series_view import InMemoryTimeSeries, Section

    grid = _grid()
    frames = [np.full(_SHAPE, np.nan), np.where(grid.mask, 1.0, np.nan)]
    view, plotter = _view(InMemoryTimeSeries("t", "K", grid, [0.0, 1.0], frames))
    view.set_section(Section(axis=2, layer=0))
    values = view.shown_values()
    assert values is not None
    assert values.size == 0
    view.set_frame(1)
    _assert_section_drawn(view, plotter, keeps_low=True)
    view.set_frame(0)
    values = view.shown_values()
    assert values is not None
    assert values.size == 0


def test_a_layer_outside_the_metal_becomes_the_nearest_one(qapp: QApplication) -> None:
    from mrfoundry.app.time_series_view import Section

    view, _ = _view(_casting())
    view.set_section(Section(axis=2, layer=99))
    assert view.section == Section(axis=2, layer=6)
    view.set_section(Section(axis=0, layer=-1, outline=True))
    assert view.section == Section(axis=0, layer=0, outline=True)


def test_the_outline_is_drawn_when_it_is_switched_on(qapp: QApplication) -> None:
    view, plotter = _view(_casting())
    assert not view.outline_check.isEnabled()
    view.section_combo.setCurrentIndex(1)
    outline, kwargs, actor = plotter.meshes[3]
    assert not actor.visible
    assert kwargs["pickable"] is False
    view.outline_check.setChecked(True)
    assert actor.visible
    # It is that of the whole casting, not of the kept part.
    high = [
        o + n * d
        for o, n, d in zip(_CASTING_ORIGIN_M, _CASTING_SHAPE, _CASTING_SPACING_M, strict=True)
    ]
    np.testing.assert_allclose(outline.points.min(axis=0), _CASTING_ORIGIN_M)
    np.testing.assert_allclose(outline.points.max(axis=0), high)
    before = np.array(outline.points)
    plotter.renderer.camera.position = (1.0, -1.0, 1.0)
    plotter.render()
    assert before.shape != outline.points.shape or not np.array_equal(before, outline.points)
    view.outline_check.setChecked(False)
    assert not actor.visible


def test_the_texts_say_what_the_section_does_not_change(
    qapp: QApplication, accessible: None
) -> None:
    view, _ = _view(_casting())
    color_range, whole = view.range_label.text(), view.frame_values_label.text()
    assert whole == "Metal voxels in this frame: lowest 0 K, highest 206 K"
    assert view.section_position_label.text() == ""
    view.section_combo.setCurrentIndex(1)
    text = "Whole metal in this frame, not only the section: lowest 0 K, highest 206 K"
    for layer, position in ((1, "-15"), (3, "5"), (6, "35")):  # the centers of the voxels
        view.section_slider.setValue(layer)
        assert view.section_position_label.text() == f"X = {position} mm"
        assert _read(view.section_slider) == ("Section layer", str(layer), f"X = {position} mm")
        assert view.frame_values_label.text() == text
    assert view.range_label.text() == color_range
    view.decimal_point = lambda: ","
    view.section_combo.setCurrentIndex(3)
    view.section_slider.setValue(1)
    assert view.section_position_label.text() == "Z = 5,5 mm"
    view.section_combo.setCurrentIndex(0)
    assert view.frame_values_label.text() == whole
    assert view.section_position_label.text() == ""


def test_the_section_needs_a_3d_view_and_values(qapp: QApplication) -> None:
    from mrfoundry.app.time_series_view import InMemoryTimeSeries, TimeSeriesView

    without_view = TimeSeriesView(_casting())
    assert without_view.section_combo.isHidden()
    assert without_view.outline_check.isHidden()
    nothing = InMemoryTimeSeries("t", "K", _grid(), [0.0], [np.full(_SHAPE, np.nan)])
    view, plotter = _view(nothing)
    assert not view.section_combo.isEnabled()
    view.section_combo.setCurrentIndex(1)
    assert plotter.meshes == []


def test_clear_removes_the_section(qapp: QApplication) -> None:
    from mrfoundry.app.time_series_view import Section

    view, plotter = _view(_casting())
    view.set_section(Section(axis=0, layer=1, outline=True))
    view.clear()
    assert set(plotter.removed) == {actor for *_, actor in plotter.meshes}
    assert plotter.renderer.observers == {}
    for widget in (view.section_combo, view.section_slider, view.outline_check):
        assert not widget.isEnabled()
    view.section_slider.setValue(1)
    assert len(plotter.meshes) == 5


@pytest.mark.skipif(
    sys.platform == "win32" and "CI" in os.environ,
    reason="the Windows CI runners cannot create a VTK OpenGL context",
)
@pytest.mark.parametrize("gaps", [False, True])
def test_the_colors_on_the_section_are_those_of_the_color_bar(
    qapp: QApplication, gaps: bool
) -> None:
    from mrfoundry.app.time_series_view import Section, TimeSeriesView

    plotter = _OffScreenPlotter(off_screen=True, window_size=[600, 600])
    try:
        source = _casting(gaps=gaps, frame_count=2)
        view = TimeSeriesView(source, cast("QtInteractor", plotter))
        _pixels(plotter)  # pyvista fits the camera at the first picture
        grid, axis, layer = source.grid, 1, 1
        view.set_section(Section(axis, layer))
        table = plotter.scalar_bars["t [K]"].GetLookupTable()
        for direction in (1.0, -1.0):  # from both sides, so each time the other one is hidden
            plotter.renderer.view_vector((0.0, direction, 0.0), viewup=(0.0, 0.0, 1.0))
            box = plotter.renderer.bounds
            corner = np.array(_CASTING_ORIGIN_M)
            far = corner + np.array(_CASTING_SHAPE) * _CASTING_SPACING_M
            np.testing.assert_allclose((*box[::2], *box[1::2]), (*corner, *far), atol=1e-6)
            for frame in (0, 1):
                view.set_frame(frame)
                pixels = _pixels(plotter)
                values = source.frame_values(frame)
                face_m = corner[axis] + (layer + (direction > 0)) * _CASTING_SPACING_M[axis]
                compared = 0
                for i, k in itertools.product(range(_CASTING_SHAPE[0]), range(_CASTING_SHAPE[2])):
                    value = values[i, layer, k]
                    if np.isnan(value):
                        continue
                    point = [grid.centers_m(0)[i], face_m, grid.centers_m(2)[k], 1.0]
                    plotter.renderer.SetWorldPoint(*point)
                    plotter.renderer.WorldToDisplay()
                    x, y, _depth = plotter.renderer.GetDisplayPoint()
                    if y < 130:  # the color bar is in front
                        continue
                    color = [0.0] * 3
                    table.GetColor(value, color)
                    shown = pixels[len(pixels) - 1 - round(y), round(x)] / 255.0
                    np.testing.assert_allclose(shown, color, atol=1.5 / 255.0)
                    compared += 1
                assert compared > 15
        view.clear()
    finally:
        plotter.close()


# -- color range -------------------------------------------------------------------


def test_the_color_range_is_the_range_over_all_frames(qapp: QApplication) -> None:
    from mrfoundry.app.time_series_view import InMemoryTimeSeries, series_value_range

    grid = _grid()
    outside = ~grid.mask
    first = np.where(grid.mask, 300.0, np.nan)
    first[0, 0, 0] = 290.0
    first[1, 0, 0] = 1.0  # outside the solid
    second = np.where(grid.mask, 310.0, np.nan)
    second[2, 1, 1] = 1500.0
    second[outside] = 9999.0  # outside the solid: not part of the range
    third = np.full(_SHAPE, np.nan)
    series = InMemoryTimeSeries("temperature", "K", grid, [0.0, 1.0, 2.0], [first, second, third])

    assert series_value_range(series) == (290.0, 1500.0)
    view, plotter = _view(series)
    assert view.value_range == (290.0, 1500.0)
    _, kwargs, _ = plotter.meshes[0]
    assert kwargs["clim"] == (290.0, 1500.0)
    assert kwargs["scalar_bar_args"]["title"] == "temperature [K]"
    assert view.range_label.text() == "Color range over all frames: 290\u20131500 K"
    # Another frame reuses the actor and its color range: the colors do not jump.
    view.set_frame(1)
    assert len(plotter.meshes) == 1


def test_only_a_series_with_missing_values_is_drawn_translucent(qapp: QApplication) -> None:
    from mrfoundry.app.time_series_view import InMemoryTimeSeries

    grid = _grid()
    # NaN outside the solid is not drawn, so it does not count.
    whole = np.where(grid.mask, 1.0, np.nan)
    _, plotter = _view(InMemoryTimeSeries("t", "K", grid, [0.0, 1.0], [whole, whole]))
    assert plotter.meshes[0][1]["nan_opacity"] == 1.0

    missing = whole.copy()
    missing[0, 0, 0] = np.nan
    _, plotter = _view(InMemoryTimeSeries("t", "K", grid, [0.0, 1.0], [whole, missing]))
    assert plotter.meshes[0][1]["nan_opacity"] == 0.0


def test_one_frame_does_not_crash(qapp: QApplication) -> None:
    view, plotter = _view(_series(1))
    assert view.slider.maximum() == 1
    assert view.time_label.text() == "Frame 1 of 1, t = 0 s"
    view.play_button.click()
    assert not view.is_playing
    # A single value: the range is that value (VTK draws it with one color).
    assert view.value_range == (0.0, 0.0)
    assert plotter.meshes[0][1]["clim"] == (0.0, 0.0)
    view.clear()


def test_zero_frames_do_not_crash(qapp: QApplication) -> None:
    from mrfoundry.app.time_series_view import InMemoryTimeSeries

    view, plotter = _view(InMemoryTimeSeries("t", "K", _grid(), [], []))
    assert view.frame_index == 0
    assert not view.slider.isEnabled()
    assert not view.play_button.isEnabled()
    assert view.time_label.text() == "No frames to play."
    assert view.range_label.text() == "No values to show."
    assert view.value_range is None
    view.play()
    view.timer.timeout.emit()
    assert not view.is_playing
    assert plotter.meshes == []
    assert view.shown_values() is None
    view.clear()


def test_without_a_plotter_only_the_controls_work(qapp: QApplication) -> None:
    from mrfoundry.app.time_series_view import TimeSeriesView

    view = TimeSeriesView(_series(3))
    view.play()
    view.timer.timeout.emit()
    assert view.frame_index == 1
    assert view.shown_values() is None
    view.clear()
    assert not view.is_playing


def test_a_series_with_only_nan_draws_nothing(qapp: QApplication) -> None:
    from mrfoundry.app.time_series_view import InMemoryTimeSeries

    frames = [np.full(_SHAPE, np.nan), np.full(_SHAPE, np.nan)]
    view, plotter = _view(InMemoryTimeSeries("t", "K", _grid(), [0.0, 1.0], frames))
    assert view.value_range is None
    view.set_frame(1)
    assert plotter.meshes == []
    assert view.range_label.text() == "No values to show."


def test_a_still_picture_has_one_frame(qapp: QApplication) -> None:
    from mrfoundry.app.time_series_view import StillPicture, TimeSeriesView

    still = StillPicture(lambda: "", "red", lambda: "", lambda count, total: f"{count}/{total}")
    with pytest.raises(ValueError, match="one frame, got 2"):
        TimeSeriesView(_series(2), still=still)


def test_clear_removes_the_actor_and_the_color_bar(qapp: QApplication) -> None:
    view, plotter = _view(_series(3))
    _, _, actor = plotter.meshes[0]
    assert len(plotter.renderer.actors) == 5
    view.play()
    view.clear()
    assert not view.is_playing
    assert plotter.removed == [actor]
    assert plotter.removed_bars == ["fill_fraction [1]"]
    assert plotter.renderer.actors == []
    assert view.shown_values() is None
    assert view.shown_legend_labels() == []
    # The view is finished: the controls are off and nothing comes back.
    assert not view.slider.isEnabled()
    assert not view.play_button.isEnabled()
    view.set_frame(2)
    view.play()
    assert not view.is_playing
    assert len(plotter.meshes) == 1


# -- color bar -----------------------------------------------------------------------


def test_the_color_bar_uses_the_app_legend_layout(qapp: QApplication) -> None:
    from mrfoundry.app.legend_labels import LEGEND_LABEL_COUNT, LEGEND_POSITION, LEGEND_SIZE

    _, plotter = _view(_series(3))
    args = plotter.meshes[0][1]["scalar_bar_args"]
    assert args["n_labels"] == LEGEND_LABEL_COUNT
    assert (args["position_x"], args["position_y"]) == LEGEND_POSITION
    assert (args["width"], args["height"]) == LEGEND_SIZE
    assert not args["vertical"]


def test_the_color_bar_labels_use_the_decimal_point_of_the_ui(qapp: QApplication) -> None:
    view, plotter = _view(_series(3))
    assert view.shown_legend_labels() == ["0.0", "0.5", "1.0", "1.5", "2.0"]
    bar = plotter.bars["fill_fraction [1]"]
    assert not bar.GetDrawTickLabels()
    view.decimal_point = lambda: ","
    view.retranslate_ui()
    assert view.shown_legend_labels() == ["0,0", "0,5", "1,0", "1,5", "2,0"]
    # The labels are replaced, not added again.
    assert len(plotter.renderer.actors) == 5


def test_close_frame_times_read_differently(qapp: QApplication) -> None:
    from mrfoundry.app.time_series_view import InMemoryTimeSeries

    frames = [np.zeros(_SHAPE), np.ones(_SHAPE)]
    view, _ = _view(InMemoryTimeSeries("t", "K", _grid(), [1000.2, 1000.4], frames))
    first = view.time_label.text()
    view.set_frame(1)
    assert view.time_label.text() != first
    assert view.time_label.text() == "Frame 2 of 2, t = 1000.4 s"


def test_frame_times_closer_than_six_digits_read_differently(qapp: QApplication) -> None:
    from mrfoundry.app.time_series_view import InMemoryTimeSeries

    # 0.1 ms steps at t = 123 s: 6 significant digits print 123.456 for both.
    frames = [np.zeros(_SHAPE), np.ones(_SHAPE), np.full(_SHAPE, 2.0)]
    times = [0.0001, 123.4561, 123.4562]
    view, _ = _view(InMemoryTimeSeries("t", "K", _grid(), times, frames))
    texts = []
    for index in range(len(times)):
        view.set_frame(index)
        texts.append(view.time_label.text())
    assert texts == [
        "Frame 1 of 3, t = 0.0001 s",
        "Frame 2 of 3, t = 123.4561 s",
        "Frame 3 of 3, t = 123.4562 s",
    ]
    view.decimal_point = lambda: ","
    view.retranslate_ui()
    assert view.time_label.text() == "Frame 3 of 3, t = 123,4562 s"


def test_the_ends_of_a_narrow_color_range_read_differently(qapp: QApplication) -> None:
    from mrfoundry.app.time_series_view import InMemoryTimeSeries

    # 4 significant digits print 300 for both ends.
    frames = [np.full(_SHAPE, 300.01), np.full(_SHAPE, 300.02)]
    view, _ = _view(InMemoryTimeSeries("temperature", "K", _grid(), [0.0, 1.0], frames))
    assert view.range_label.text() == "Color range over all frames: 300.01\u2013300.02 K"
    assert view.shown_legend_labels() == ["300.010", "300.012", "300.015", "300.017", "300.020"]


def test_a_color_range_of_one_value_keeps_four_digits(qapp: QApplication) -> None:
    from mrfoundry.app.time_series_view import InMemoryTimeSeries

    frames = [np.full(_SHAPE, 300.0123), np.full(_SHAPE, 300.0123)]
    view, _ = _view(InMemoryTimeSeries("temperature", "K", _grid(), [0.0, 1.0], frames))
    assert view.range_label.text() == "Color range over all frames: 300\u2013300 K"


@pytest.mark.parametrize(
    ("values", "min_digits", "expected"),
    [
        ([], 6, 6),
        ([1.0], 6, 6),
        ([0.0, 0.5, 1.0], 6, 6),
        ([123.4561, 123.4562], 6, 7),
        ([123.4562, 0.0001, 123.4561], 6, 7),  # not sorted
        ([300.01, 300.02], 4, 5),
        ([2.0, 2.0, 3.0], 4, 4),  # equal values add no digits
        ([1.0, float("nan"), float("nan"), float("inf")], 4, 4),
        ([1.0, 1.0 + 2**-52], 4, 17),  # neighboring doubles
    ],
)
def test_distinguishing_digits(values: list[float], min_digits: int, expected: int) -> None:
    from mrfoundry.app.time_series_view import distinguishing_digits
    from mrfoundry.core.units import format_significant

    digits = distinguishing_digits(values, min_digits)
    assert digits == expected
    finite = {value for value in values if np.isfinite(value)}
    assert len({format_significant(value, digits) for value in finite}) == len(finite)


def test_distinguishing_digits_rejects_no_digits() -> None:
    from mrfoundry.app.time_series_view import distinguishing_digits

    with pytest.raises(ValueError, match="min_digits"):
        distinguishing_digits([1.0, 2.0], 0)


# -- color bar in a narrow 3D view ---------------------------------------------------

_needs_view_size = pytest.mark.skipif(
    sys.platform == "win32", reason="the unshown window has no 3D view size"
)


@pytest.fixture
def shown_view_3d(
    qapp: QApplication, dispose_window: Callable[[QApplication, QWidget], None]
) -> Iterator[tuple[QMainWindow, View3D]]:
    """The real 3D view of the main window, alone in a shown window."""
    from PySide6.QtWidgets import QMainWindow

    from mrfoundry.app.main_window import View3D

    window = QMainWindow()
    plotter = View3D(window)
    window.setCentralWidget(plotter)
    window.show()
    try:
        yield window, plotter
    finally:
        plotter.close()
        dispose_window(qapp, window)


def _temperatures(quantity: str = "temperature") -> InMemoryTimeSeries:
    from mrfoundry.app.time_series_view import InMemoryTimeSeries

    frames = [np.full(_SHAPE, value) for value in (300.0, 900.0, 1500.0)]
    return InMemoryTimeSeries(quantity, "K", _grid(), [0.0, 1.0, 2.0], frames)


def _resize_view(
    qapp: QApplication,
    window: QMainWindow,
    plotter: View3D,
    width_px: int,
    height_px: int = 400,
) -> None:
    """Give the 3D view a size and let the event loop deliver the resize and the refit."""
    window.resize(width_px, height_px)
    size = (width_px, height_px)
    deadline = time.monotonic() + 10.0
    while (plotter.width(), plotter.height()) != size and time.monotonic() < deadline:
        qapp.processEvents()
    assert (plotter.width(), plotter.height()) == size
    for _ in range(5):
        qapp.processEvents()


def _drawn_title(plotter: View3D) -> str:
    (bar,) = plotter.scalar_bars.values()
    return str(bar.GetTitle())


def _assert_legend_fits(view: TimeSeriesView, plotter: View3D) -> None:
    """Measure the drawn title and labels: inside the view, and no label over another."""
    from vtkmodules.vtkRenderingCore import vtkTextActor

    render_window = plotter.render_window
    assert render_window is not None
    assert render_window.GetSize()[0] == plotter.width()
    (bar,) = plotter.scalar_bars.values()
    title = vtkTextActor()
    title.SetInput(bar.GetTitle())
    title.SetTextScaleModeToNone()
    title.GetTextProperty().ShallowCopy(bar.GetTitleTextProperty())
    box = [0.0] * 4
    title.GetBoundingBox(plotter.renderer, box)
    assert box[1] - box[0] <= plotter.width()

    extents = []
    for label in view._legend_label_actors:
        label.GetBoundingBox(plotter.renderer, box)
        x, _y = label.GetPositionCoordinate().GetComputedDisplayValue(plotter.renderer)
        extents.append((x + box[0], x + box[1]))
    assert all(left[1] < right[0] for left, right in itertools.pairwise(extents)), extents


@_needs_view_size
@pytest.mark.parametrize("language", ["en", "pl"])
def test_the_legend_is_fitted_when_the_view_is_resized(
    qapp: QApplication, shown_view_3d: tuple[QMainWindow, View3D], language: str
) -> None:
    from PySide6.QtCore import QTranslator

    from mrfoundry.app.languages import ensure_translation_binary
    from mrfoundry.app.time_series_view import TimeSeriesView

    window, plotter = shown_view_3d
    _resize_view(qapp, window, plotter, 1000)
    translator = QTranslator()
    if language == "pl":
        assert translator.load(str(ensure_translation_binary("pl")))
        qapp.installTranslator(translator)
    try:
        view = TimeSeriesView(_temperatures(), plotter)
        point = "," if language == "pl" else "."
        view.decimal_point = lambda: point
        view.retranslate_ui()
        title = view.legend_title()
        labels = [f"{value}{point}0" for value in (300, 600, 900, 1200, 1500)]
        assert _drawn_title(plotter) == title == "temperature [K]"
        assert view.shown_legend_labels() == labels

        # Fewer labels, with the same numbers as in a wide view.
        _resize_view(qapp, window, plotter, 400)
        assert view.shown_legend_labels() == labels[::2]
        assert _drawn_title(plotter) == title
        _assert_legend_fits(view, plotter)

        _resize_view(qapp, window, plotter, 80)
        shortened = _drawn_title(plotter)
        assert "\u2026" in shortened
        assert shortened.endswith("[K]")
        assert view.shown_legend_labels() == []
        _assert_legend_fits(view, plotter)
        assert view.value_range == (300.0, 1500.0)
        (bar,) = plotter.scalar_bars.values()
        assert bar.GetLookupTable().GetRange() == (300.0, 1500.0)

        # A view without labels must get them back.
        _resize_view(qapp, window, plotter, 1000)
        assert _drawn_title(plotter) == title
        assert view.shown_legend_labels() == labels
        view.clear()
    finally:
        qapp.removeTranslator(translator)


@_needs_view_size
def test_the_color_bar_makes_room_for_its_labels_in_a_low_view(
    qapp: QApplication, shown_view_3d: tuple[QMainWindow, View3D]
) -> None:
    from mrfoundry.app.legend_labels import LEGEND_POSITION
    from mrfoundry.app.time_series_view import TimeSeriesView

    window, plotter = shown_view_3d
    _resize_view(qapp, window, plotter, 1000)
    view = TimeSeriesView(_temperatures(), plotter)
    (bar,) = plotter.scalar_bars.values()
    labels = view.shown_legend_labels()
    assert len(labels) == 5
    assert bar.GetPosition() == pytest.approx(LEGEND_POSITION)

    for height_px in (240, 146, 95):
        _resize_view(qapp, window, plotter, 1000, height_px)
        assert view.shown_legend_labels() == labels
        assert bar.GetPosition()[1] > LEGEND_POSITION[1]
        strip_px = bar.GetPosition()[1] * height_px
        for label in view._legend_label_actors:
            box = [0.0] * 4
            label.GetBoundingBox(plotter.renderer, box)
            _x, y = label.GetPositionCoordinate().GetComputedDisplayValue(plotter.renderer)
            assert y + box[2] >= 0  # above the bottom of the view
            assert y + box[3] <= strip_px  # and below the bar

    # No room at all: no number rather than half of one.
    _resize_view(qapp, window, plotter, 1000, 30)
    assert view.shown_legend_labels() == []

    _resize_view(qapp, window, plotter, 1000)
    assert view.shown_legend_labels() == labels
    assert bar.GetPosition() == pytest.approx(LEGEND_POSITION)
    view.clear()


@_needs_view_size
def test_a_new_language_is_fitted_and_the_bar_is_still_removed(
    qapp: QApplication,
    shown_view_3d: tuple[QMainWindow, View3D],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from mrfoundry.app.time_series_view import TimeSeriesView

    window, plotter = shown_view_3d
    _resize_view(qapp, window, plotter, 170)
    view = TimeSeriesView(_temperatures(), plotter)
    assert _drawn_title(plotter) == "temperature [K]"

    # A language whose title is longer (the Polish text of the title is the English one).
    monkeypatch.setattr(view, "legend_title", lambda: "temperature of the casting [K]")
    view.retranslate_ui()
    title = _drawn_title(plotter)
    assert "\n" in title
    assert title.replace("\n", " ") == "temperature of the casting [K]"
    _assert_legend_fits(view, plotter)

    view.clear()
    assert len(plotter.scalar_bars) == 0


@_needs_view_size
def test_another_series_in_a_narrow_view_is_fitted(
    qapp: QApplication, shown_view_3d: tuple[QMainWindow, View3D]
) -> None:
    from mrfoundry.app.time_series_view import TimeSeriesView

    window, plotter = shown_view_3d
    _resize_view(qapp, window, plotter, 80)
    first = TimeSeriesView(_temperatures(), plotter)
    assert _drawn_title(plotter) != first.legend_title()
    _assert_legend_fits(first, plotter)
    first.clear()

    second = TimeSeriesView(_temperatures("solidus temperature"), plotter)
    assert _drawn_title(plotter) != second.legend_title()
    _assert_legend_fits(second, plotter)
    # The cleared view draws nothing when the 3D view is resized.
    _resize_view(qapp, window, plotter, 1000)
    assert first.shown_legend_labels() == []
    assert _drawn_title(plotter) == "solidus temperature [K]"
    assert len(second.shown_legend_labels()) == 5
    second.clear()
    assert len(plotter.scalar_bars) == 0


@_needs_view_size
def test_a_legend_drawn_in_a_hidden_view_is_fitted_when_it_is_shown(
    qapp: QApplication, shown_view_3d: tuple[QMainWindow, View3D]
) -> None:
    from mrfoundry.app.time_series_view import TimeSeriesView

    window, plotter = shown_view_3d
    _resize_view(qapp, window, plotter, 80)
    window.hide()
    view = TimeSeriesView(_temperatures(), plotter)
    assert _drawn_title(plotter) == "temperature [K]"
    assert len(view.shown_legend_labels()) == 5
    # Shown again with the same size: there is no resize.
    window.show()
    _resize_view(qapp, window, plotter, 80)
    assert view.shown_legend_labels() == []
    _assert_legend_fits(view, plotter)
    view.clear()


@_needs_view_size
def test_playing_measures_no_text(
    qapp: QApplication,
    shown_view_3d: tuple[QMainWindow, View3D],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from mrfoundry.app import time_series_view
    from mrfoundry.app.time_series_view import TimeSeriesView

    window, plotter = shown_view_3d
    _resize_view(qapp, window, plotter, 170)
    calls: list[str] = []
    for name in ("legend_title_fitted", "legend_tick_actors_fitted"):
        fit = getattr(time_series_view, name)

        def counted(*args: Any, _name: str = name, _fit: Any = fit, **kwargs: Any) -> Any:
            calls.append(_name)
            return _fit(*args, **kwargs)

        monkeypatch.setattr(time_series_view, name, counted)
    view = TimeSeriesView(_temperatures(), plotter)
    assert calls == ["legend_title_fitted", "legend_tick_actors_fitted"]
    for index in (1, 2, 0):
        view.set_frame(index)
        qapp.processEvents()
    assert len(calls) == 2
    view.clear()


@_needs_view_size
def test_the_player_outlives_a_deleted_3d_view(qapp: QApplication) -> None:
    from PySide6.QtCore import QCoreApplication, QEvent
    from PySide6.QtWidgets import QMainWindow

    from mrfoundry.app.main_window import View3D
    from mrfoundry.app.time_series_view import TimeSeriesView

    window = QMainWindow()
    plotter = View3D(window)
    window.setCentralWidget(plotter)
    window.show()
    _resize_view(qapp, window, plotter, 400)
    view = TimeSeriesView(_temperatures(), plotter)
    window.resize(300, 400)
    assert view._refit_timer.isActive()
    plotter.close()
    plotter.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    with pytest.raises(RuntimeError, match="already deleted"):
        plotter.isVisible()
    # Called directly: an exception in a slot would only be printed.
    view._refit_legend()
    view.retranslate_ui()
    view.clear()
    assert view.shown_legend_labels() == []
    assert not view._refit_timer.isActive()
    window.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


# -- color bar over the casting ------------------------------------------------------


class _OffScreenPlotter(pv.Plotter):
    """A plotter that renders without a window, with the Qt calls TimeSeriesView makes."""

    def isVisible(self) -> bool:
        return True

    def width(self) -> int:
        return int(self.window_size[0])

    def height(self) -> int:
        return int(self.window_size[1])

    def devicePixelRatioF(self) -> float:
        return 1.0

    def installEventFilter(self, _watcher: object) -> None:
        pass

    def removeEventFilter(self, _watcher: object) -> None:
        pass


def _pixels(plotter: pv.Plotter) -> np.ndarray:
    plotter.render()
    return np.asarray(plotter.screenshot(None, return_img=True), dtype=float)[:, :, :3]


def _contrast_to_black(pixels: np.ndarray) -> np.ndarray:
    """The WCAG contrast ratio of each sRGB pixel to black."""
    srgb = pixels / 255.0
    linear = np.where(srgb <= 0.04045, srgb / 12.92, ((srgb + 0.055) / 1.055) ** 2.4)
    return np.asarray((linear @ (0.2126, 0.7152, 0.0722) + 0.05) / 0.05)


@pytest.mark.skipif(
    sys.platform == "win32" and "CI" in os.environ,
    reason="the Windows CI runners cannot create a VTK OpenGL context",
)
@pytest.mark.parametrize("size_px", [(880, 340), (440, 140)])
@pytest.mark.parametrize("quantity", ["Temperature", "Solid fraction", "Udział fazy stałej"])
def test_the_color_bar_can_be_read_over_a_dark_casting(
    qapp: QApplication, size_px: tuple[int, int], quantity: str
) -> None:
    from mrfoundry.app.time_series_view import TimeSeriesView

    plotter = _OffScreenPlotter(off_screen=True, window_size=list(size_px))
    try:
        # The first frame has the darkest color everywhere.
        view = TimeSeriesView(_temperatures(quantity), cast("QtInteractor", plotter))
        plotter.renderer.view_isometric()
        _pixels(plotter)  # pyvista fits the camera again at the first picture
        plotter.renderer.GetActiveCamera().Zoom(20.0)
        shown = _pixels(plotter)
        assert _contrast_to_black(shown[:20]).max() < 3.0, "the casting must fill the view"

        (bar,) = plotter.scalar_bars.values()
        labels = view._legend_label_actors
        assert labels
        texts = [bar.GetTitleTextProperty(), *(label.GetTextProperty() for label in labels)]
        for text in texts:
            assert text.GetColor() == (0.0, 0.0, 0.0)
            # The place of a text is where the picture changes without it.
            opacities = text.GetOpacity(), text.GetBackgroundOpacity()
            text.SetOpacity(0.0)
            text.SetBackgroundOpacity(0.0)
            rows, columns = np.nonzero(np.abs(shown - _pixels(plotter)).sum(axis=2))
            text.SetOpacity(opacities[0])
            text.SetBackgroundOpacity(opacities[1])
            assert rows.size > 0, "the text is not drawn"
            box = shown[rows.min() : rows.max() + 1, columns.min() : columns.max() + 1]
            # The letters cover less than half of the box, so the median is what is behind them.
            # 4.5 to 1 is the least contrast of WCAG 2.2, success criterion 1.4.3.
            assert np.median(_contrast_to_black(box)) >= 4.5
        view.clear()
    finally:
        plotter.close()


# -- translation ---------------------------------------------------------------------


def test_the_speed_box_fits_the_texts_of_a_new_language(qapp: QApplication) -> None:
    from PySide6.QtCore import QTranslator
    from PySide6.QtWidgets import QComboBox

    from mrfoundry.app.languages import ensure_translation_binary

    translator = QTranslator()
    assert translator.load(str(ensure_translation_binary("pl")))
    qapp.installTranslator(translator)
    try:
        view, _ = _view(_series(3))
        view.resize(440, 200)  # the least width in the window of the results
        view.show()
        qapp.processEvents()
        assert view.speed_combo.itemText(0) == "1 kl./s"
    finally:
        qapp.removeTranslator(translator)
    view.retranslate_ui()
    qapp.processEvents()
    fresh = QComboBox()
    for item in range(view.speed_combo.count()):
        fresh.addItem(view.speed_combo.itemText(item))
    assert fresh.itemText(0) == "1 frames/s"
    assert view.speed_combo.width() >= fresh.sizeHint().width()
    view.close()


def test_the_texts_follow_a_switch_to_polish(qapp: QApplication) -> None:
    from PySide6.QtCore import QTranslator

    from mrfoundry.app.languages import ensure_translation_binary

    view, _ = _view(_series(3))
    view.set_frame(1)
    translator = QTranslator()
    assert translator.load(str(ensure_translation_binary("pl")))
    qapp.installTranslator(translator)
    try:
        # Installing a translator sends LanguageChange; the view retranslates itself.
        qapp.processEvents()
        assert view.play_button.text() == "&Odtwórz"
        view.decimal_point = lambda: ","
        view.retranslate_ui()
        assert view.time_label.text() == "Klatka 2 z 3, t = 0,5 s"
        assert view.play_button.text() == "&Odtwórz"
        assert view.speed_label.text() == "&Szybkość:"
        assert view.section_label.text() == "&Przekrój:"
        assert view.section_combo.itemText(0) == "Brak"
        assert view.speed_combo.itemText(0) == "1 kl./s"
        assert view.range_label.text() == "Zakres kolorów dla wszystkich klatek: 0\u20132 1"
        assert view.frame_values_label.text() == "Woksele metalu w tej klatce: od 1 1 do 1 1"
    finally:
        qapp.removeTranslator(translator)
    view.retranslate_ui()
    assert view.play_button.text() == "&Play"
