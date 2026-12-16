"""TimeSeriesView: playback of synthetic frames, driven by a stub plotter (no OpenGL).

The frames are synthetic: frame ``n`` has the value ``n`` in every voxel inside the solid,
and NaN outside, except where a test says otherwise.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, cast

import numpy as np
import pytest

from mrfoundry.mesh import VoxelGrid

if TYPE_CHECKING:
    from PySide6.QtWidgets import QApplication
    from pyvistaqt import QtInteractor

    from mrfoundry.app.time_series_view import InMemoryTimeSeries, TimeSeriesView

pytestmark = pytest.mark.gui

_SHAPE = (3, 2, 2)
_SPACING_M = (0.01, 0.01, 0.01)


def _grid() -> VoxelGrid:
    mask = np.ones(_SHAPE, dtype=bool)
    mask[0, 0, 0] = False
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
    pass


class _StubPlotter:
    """The plotter calls TimeSeriesView makes, recorded instead of rendered."""

    def __init__(self) -> None:
        self.meshes: list[tuple[Any, dict[str, Any], _StubActor]] = []
        self.removed: list[_StubActor] = []
        self.bars: dict[str, object] = {}
        self.removed_bars: list[str] = []
        self.render_count = 0

    def add_mesh(self, mesh: Any, **kwargs: Any) -> _StubActor:
        actor = _StubActor()
        self.meshes.append((mesh, kwargs, actor))
        self.bars[kwargs["scalar_bar_args"]["title"]] = object()
        return actor

    def remove_actor(self, actor: _StubActor, **_kwargs: Any) -> bool:
        self.removed.append(actor)
        return True

    def remove_scalar_bar(self, title: str, **_kwargs: Any) -> None:
        self.removed_bars.append(title)
        del self.bars[title]

    def render(self) -> None:
        self.render_count += 1

    @property
    def scalar_bars(self) -> _StubPlotter:
        """pyvista's ``ScalarBars``: membership by title and ``remove_scalar_bar``."""
        return self

    def __contains__(self, title: object) -> bool:
        return title in self.bars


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
    assert view.slider.minimum() == 0
    assert view.slider.maximum() == 3
    shown: list[int] = []
    view.frame_changed.connect(shown.append)

    view.slider.setValue(2)
    assert view.frame_index == 2
    view.set_frame(1)
    assert view.slider.value() == 1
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

    grid = VoxelGrid(mask=np.ones(_SHAPE, dtype=bool), origin_m=(0, 0, 0), spacing_m=_SPACING_M)
    values = np.arange(np.prod(_SHAPE), dtype=np.float64).reshape(_SHAPE)
    view, plotter = _view(InMemoryTimeSeries("t", "K", grid, [0.0], [values]))
    mesh, _, _ = plotter.meshes[0]
    centers = mesh.cell_centers().points
    indices = np.floor(centers / np.array(_SPACING_M)).astype(int)
    shown = view.shown_values()
    assert shown is not None
    expected = values[indices[:, 0], indices[:, 1], indices[:, 2]]
    np.testing.assert_array_equal(shown, expected)


# -- play, pause and speed -----------------------------------------------------------


def test_play_advances_frames_and_stops_at_the_last(qapp: QApplication) -> None:
    view, _ = _view(_series(3))
    view.play_button.click()
    assert view.is_playing
    assert view.play_button.isChecked()
    assert view.play_button.text() == "&Pause"

    view.timer.timeout.emit()
    assert view.frame_index == 1
    assert view.is_playing
    view.timer.timeout.emit()
    assert view.frame_index == 2
    assert not view.is_playing
    assert not view.play_button.isChecked()
    assert view.play_button.text() == "&Play"


def test_play_at_the_last_frame_starts_again_from_the_first(qapp: QApplication) -> None:
    view, _ = _view(_series(3))
    view.set_frame(2)
    view.play()
    assert view.frame_index == 0
    assert view.is_playing
    view.pause()


def test_play_with_the_real_timer_reaches_the_last_frame(qapp: QApplication) -> None:
    import time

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
    assert not view.play_button.isChecked()
    assert view.frame_index == 1
    view.pause()
    assert view.frame_index == 1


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


# -- color range ---------------------------------------------------------------------


def test_the_color_range_is_the_range_over_all_frames(qapp: QApplication) -> None:
    from mrfoundry.app.time_series_view import InMemoryTimeSeries, series_value_range

    grid = _grid()
    outside = ~grid.mask
    first = np.where(grid.mask, 300.0, np.nan)
    first[1, 0, 0] = 290.0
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
    # The range stays when another frame is shown: the colors do not jump.
    view.set_frame(1)
    assert len(plotter.meshes) == 1
    assert plotter.meshes[0][1]["clim"] == (290.0, 1500.0)


def test_one_frame_does_not_crash(qapp: QApplication) -> None:
    view, plotter = _view(_series(1))
    assert view.slider.maximum() == 0
    assert view.time_label.text() == "Frame 1 of 1, t = 0 s"
    view.play_button.click()
    assert not view.is_playing
    assert not view.play_button.isChecked()
    # A single value: no color range for VTK, but the text gives it.
    assert view.value_range == (0.0, 0.0)
    assert plotter.meshes[0][1]["clim"] is None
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


def test_clear_removes_the_actor_and_the_color_bar(qapp: QApplication) -> None:
    view, plotter = _view(_series(3))
    _, _, actor = plotter.meshes[0]
    view.play()
    view.clear()
    assert not view.is_playing
    assert plotter.removed == [actor]
    assert plotter.removed_bars == ["fill_fraction [1]"]
    assert view.shown_values() is None


# -- translation ---------------------------------------------------------------------


def test_the_texts_follow_a_switch_to_polish(qapp: QApplication) -> None:
    from PySide6.QtCore import QTranslator

    from mrfoundry.app.languages import ensure_translation_binary

    view, _ = _view(_series(3))
    view.set_frame(1)
    translator = QTranslator()
    assert translator.load(str(ensure_translation_binary("pl")))
    qapp.installTranslator(translator)
    try:
        view.decimal_point = lambda: ","
        view.retranslate_ui()
        assert view.time_label.text() == "Klatka 2 z 3, t = 0,5 s"
        assert view.play_button.text() == "&Odtwórz"
        assert view.speed_label.text() == "&Szybkość:"
        assert view.speed_combo.itemText(0) == "1 kl./s"
        assert view.range_label.text() == "Zakres kolorów dla wszystkich klatek: 0\u20132 1"
    finally:
        qapp.removeTranslator(translator)
    view.retranslate_ui()
    assert view.play_button.text() == "&Play"
