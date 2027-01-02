"""The curves of the thermocouples in the window that plays a results file.

The runs use FICTITIOUS materials. The expected values are read from the file with h5py, not
through the code under test.
"""

from __future__ import annotations

import dataclasses
import importlib
import os
import sys
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import TYPE_CHECKING, Any

import h5py
import numpy as np
import pytest
from numpy.typing import NDArray

from mrfoundry.app.languages import LanguageSwitcher, language_decimal_point
from mrfoundry.app.solidification_series import (
    SolidificationPlayback,
    ThermocoupleCurve,
    playback_of,
)
from mrfoundry.solid import Thermocouple, load_solidification_result, save_solidification_result

if TYPE_CHECKING:
    from PySide6.QtCore import QEvent, QObject, QPointF
    from PySide6.QtGui import QImage, QPaintEvent
    from PySide6.QtWidgets import QApplication, QWidget

    from mrfoundry.app.solidification_results_window import SolidificationResultsWindow
    from mrfoundry.app.thermocouple_curves import ThermocouplePlot

pytestmark = pytest.mark.gui

_TESTS_DIRECTORY = str(Path(__file__).resolve().parent)
if _TESTS_DIRECTORY not in sys.path:
    sys.path.append(_TESTS_DIRECTORY)
window_tests = importlib.import_module("test_solidification_results_window")

_needs_opengl = pytest.mark.skipif(
    sys.platform == "win32" and "CI" in os.environ,
    reason="the Windows CI runners cannot create a VTK OpenGL context",
)

_VIEW, _CURVES, _VALUES, _PLACES = range(4)
_ZERO_CELSIUS_K = 273.15
_POINTS = (
    Thermocouple("middle of the block", (0.0225, 0.0125, 0.0125)),
    Thermocouple("<b>sand & block</b>", (0.0225, -0.0010, 0.0125)),
    Thermocouple("on the wall", (0.0225, 0.0, 0.0125)),
)
"""In the metal, in the sand beside it (its value is not interpolated), and on the contact."""


@pytest.fixture(scope="module")
def results(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """The file of a run with :data:`_POINTS`."""
    from mrfoundry.workflow import run_solidification, save_solidification_run

    folder = tmp_path_factory.mktemp("curves")

    def run_with_points(mesh: Any, inputs: Any, **options: Any) -> Any:
        return run_solidification(
            mesh, dataclasses.replace(inputs, thermocouples=_POINTS), **options
        )

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(window_tests, "run_solidification", run_with_points)
        run = window_tests._run(folder)
    save_solidification_run(run, folder / "run.h5")
    return folder / "run.h5"


@pytest.fixture(scope="module")
def without(results: Path) -> Path:
    """The same file without thermocouples."""
    path = results.with_name("without.h5")
    result = load_solidification_result(results)
    save_solidification_result(dataclasses.replace(result, thermocouples=()), path)
    return path


@pytest.fixture(scope="module")
def other(results: Path) -> Path:
    """The same file with other curves: each one runs backward."""
    path = results.with_name("other.h5")
    result = load_solidification_result(results)
    records = tuple(
        dataclasses.replace(record, temperature_k=record.temperature_k[::-1].copy())
        for record in result.thermocouples
    )
    save_solidification_result(dataclasses.replace(result, thermocouples=records), path)
    return path


@pytest.fixture(scope="module")
def in_file(results: Path) -> tuple[NDArray[np.float64], NDArray[np.float64]]:
    """The times, and the temperatures in K with one row for each thermocouple."""
    with h5py.File(results, "r") as file:
        return file["thermocouple_time_s"][()], file["thermocouple_temperature_k"][()]


@pytest.fixture
def switcher(qapp: QApplication) -> Iterator[LanguageSwitcher]:
    switcher = LanguageSwitcher(qapp)
    yield switcher
    switcher.set_language("en")


@pytest.fixture
def make_window(
    qapp: QApplication,
    switcher: LanguageSwitcher,
    dispose_window: Callable[[QApplication, QWidget], None],
) -> Iterator[Callable[..., SolidificationResultsWindow]]:
    from mrfoundry.app.solidification_results_window import SolidificationResultsWindow

    windows: list[SolidificationResultsWindow] = []

    def make(*, view_3d: bool = False) -> SolidificationResultsWindow:
        windows.append(
            SolidificationResultsWindow(
                view_3d=view_3d, decimal_point=lambda: language_decimal_point(switcher.language)
            )
        )
        return windows[-1]

    yield make
    for window in windows:
        dispose_window(qapp, window)


@pytest.fixture
def window(
    qapp: QApplication, make_window: Callable[..., SolidificationResultsWindow], results: Path
) -> SolidificationResultsWindow:
    """A shown window with the open file."""
    window = make_window()
    window.show()
    assert window_tests._open(qapp, window, results)
    return window


def _frame_time_s(window: SolidificationResultsWindow) -> float:
    assert window.player is not None
    return window.player.source.frame_time_s(window.player.frame_index)


def _items(window: SolidificationResultsWindow) -> list[str]:
    curves = window.curves_page.curve_list
    return [curves.item(row).text() for row in range(curves.count())]


def _cell(window: SolidificationResultsWindow, row: int, column: int) -> str:
    model = window.values_table.model()
    return str(model.index(row, column).data())


# -- the series ----------------------------------------------------------------------------


def test_the_playback_has_the_curves_of_the_file(
    results: Path, in_file: tuple[NDArray[np.float64], NDArray[np.float64]]
) -> None:
    result = load_solidification_result(results)
    curves = playback_of(result).thermocouples
    times, kelvin = in_file
    assert [curve.name for curve in curves] == [point.name for point in _POINTS]
    assert [curve.interpolated for curve in curves] == [True, False, False]
    for curve, record, expected in zip(curves, result.thermocouples, kelvin, strict=True):
        np.testing.assert_array_equal(curve.times_s, times)
        np.testing.assert_array_equal(curve.temperature_k, expected)
        assert curve.temperature_k.base is None
        assert not np.shares_memory(curve.temperature_k, record.temperature_k)
        assert not curve.temperature_k.flags.writeable
    assert np.ptp(kelvin[0]) > 100.0  # else the comparisons show little


# -- what is drawn -------------------------------------------------------------------------


def test_a_long_curve_keeps_its_ends_and_every_peak() -> None:
    from mrfoundry.app.thermocouple_curves import drawn_points

    rng = np.random.default_rng(1)
    times = np.cumsum(rng.uniform(0.5, 1.5, 50_000))
    values = np.sin(times / 5000.0)
    values[[12_345, 40_001]] = 9.0, -9.0  # peaks of a single point
    chosen = drawn_points(times, values, 300)
    assert len(chosen) <= 4 * 300
    assert (np.diff(chosen) > 0).all()
    assert {0, 12_345, 40_001, len(times) - 1} <= set(chosen.tolist())
    # In every column of pixels the drawn points cover the same heights as all points.
    column = np.minimum((times - times[0]) / (times[-1] - times[0]) * 300, 299).astype(int)
    for number in range(300):
        every, drawn = values[column == number], values[chosen][column[chosen] == number]
        assert (drawn.min(), drawn.max()) == (every.min(), every.max())


def test_a_short_curve_is_drawn_whole() -> None:
    from mrfoundry.app.thermocouple_curves import drawn_points

    times = np.arange(100.0)
    np.testing.assert_array_equal(drawn_points(times, times, 25), np.arange(100))


def test_the_recorded_index_is_never_after_the_time() -> None:
    from mrfoundry.app.thermocouple_curves import recorded_index

    times = np.array([0.0, 1.0, 2.0])
    assert [recorded_index(times, t) for t in (-1.0, 0.0, 0.9, 1.0, 1.1, 2.0, 5.0)] == [
        *(0, 0, 0, 1, 1, 2, 2)
    ]
    # The solver multiplies: 70 * 0.01 is a little more than the output time 0.7 of that step.
    steps = np.arange(200, dtype=np.float64) * 0.01
    assert steps[70] > 0.7
    assert [recorded_index(steps, tenth / 10) for tenth in range(20)] == list(range(0, 200, 10))


@pytest.mark.parametrize(
    ("low", "high", "most", "expected"),
    [
        (0.0, 10.0, 6, [0, 2, 4, 6, 8, 10]),
        (-3.0, 12.0, 4, [0, 5, 10]),
        (712.0, 713.0, 6, [712, 712.2, 712.4, 712.6, 712.8, 713]),
        (5.0, 5.0, 6, [5]),
    ],
)
def test_the_ticks_are_round_values(
    low: float, high: float, most: int, expected: list[float]
) -> None:
    from mrfoundry.app.thermocouple_curves import axis_ticks

    assert axis_ticks(low, high, most) == pytest.approx(expected)


def _line_colors(image: QImage, around: QPointF, half: int = 2) -> set[str]:
    x, y = round(around.x()), round(around.y())
    return {
        image.pixelColor(column, row).name()
        for column in range(x - half, x + half + 1)
        for row in range(y - half, y + half + 1)
    }


def test_each_curve_is_drawn_where_its_values_are(
    qapp: QApplication,
    window: SolidificationResultsWindow,
    in_file: tuple[NDArray[np.float64], NDArray[np.float64]],
) -> None:
    from mrfoundry.app.thermocouple_curves import ThermocouplePlot, _curve_pen

    times, kelvin = in_file
    plot = ThermocouplePlot()
    plot.resize(800, 500)
    (curve, *_others) = window._playback.thermocouples if window._playback else ()
    plot.set_curves([curve])
    image = plot.grab().toImage()
    color = _curve_pen(0, plot.palette()).color().name()
    area = plot.plot_area()
    for index in (len(times) // 4, 3 * len(times) // 4):
        point = plot.position(times[index], kelvin[0][index])
        assert area.contains(point)
        # The axes are linear from the first to the last time.
        share = (times[index] - times[0]) / (times[-1] - times[0])
        assert point.x() == pytest.approx(area.left() + share * area.width())
        assert color in _line_colors(image, point)
    hot, cold = plot.position(0.0, kelvin[0].max()), plot.position(0.0, kelvin[0].min())
    assert hot.y() < cold.y()
    plot.deleteLater()


def test_the_marker_is_drawn_at_its_time(
    qapp: QApplication, window: SolidificationResultsWindow
) -> None:
    from PySide6.QtGui import QPalette

    window.tabs.setCurrentIndex(_CURVES)
    qapp.processEvents()
    plot = window.curves_page.plot
    palette = plot.palette()
    color = palette.text().color()
    color.setAlpha(228)  # as a style can do it
    palette.setColor(QPalette.ColorRole.Text, color)
    plot.setPalette(palette)
    assert window.player is not None
    places, images = [], []
    for frame in (0, 1):
        window.player.set_frame(frame)
        places.append(plot.position(_frame_time_s(window), 300.0).x())
        images.append(plot.grab().toImage())
    assert places[0] + 10 < places[1]
    ratio = images[0].devicePixelRatio()
    # Only the marker differs between the two pictures: at its head, and on the line.
    for y in (plot.plot_area().top() - 2, plot.plot_area().center().y()):
        row = round(y * ratio)
        changed = [
            column / ratio
            for column in range(images[0].width())
            if images[0].pixelColor(column, row) != images[1].pixelColor(column, row)
        ]
        for place in places:
            assert any(abs(column - place) <= 2 for column in changed)
        assert all(min(abs(column - place) for place in places) <= 5 for column in changed)


@pytest.fixture
def written(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, QPointF]]:
    """The texts that the plot draws, with the center of the room of each."""
    from PySide6.QtCore import QRectF
    from PySide6.QtGui import QPainter

    texts: list[tuple[str, QPointF]] = []

    class Recorder(QPainter):
        def drawText(self, room: QRectF, flags: Any, text: str) -> None:  # type: ignore[override]
            texts.append((text, room.center()))
            super().drawText(room, flags, text)

    monkeypatch.setattr("mrfoundry.app.thermocouple_curves.QPainter", Recorder)
    return texts


def _plot(curves: list[ThermocoupleCurve], width_px: int, height_px: int) -> ThermocouplePlot:
    from mrfoundry.app.thermocouple_curves import ThermocouplePlot

    plot = ThermocouplePlot()
    plot.resize(width_px, height_px)
    plot.set_curves(curves)
    return plot


def _made_up(count: int) -> list[ThermocoupleCurve]:
    times = np.linspace(0.0, 90.0, 901)
    return [
        ThermocoupleCurve(f"T{n}", True, times, 400.0 + 700.0 * np.exp(-times * (n + 1) / 90.0))
        for n in range(count)
    ]


def test_the_axes_have_titles_with_units_and_labels_at_their_values(
    qapp: QApplication, written: list[tuple[str, QPointF]]
) -> None:
    plot = _plot(_made_up(1), 700, 400)
    plot.grab()
    area = plot.plot_area()
    assert {"Temperature [°C]", "Time [s]"} <= {text for text, _ in written}
    numbers = [(text, center) for text, center in written if text.replace(".", "").isdigit()]
    left = [(float(text), center) for text, center in numbers if center.x() < area.left()]
    below = [(float(text), center) for text, center in numbers if center.y() > area.bottom()]
    assert len(left) >= 3
    assert len(below) >= 3
    for celsius, center in left:
        expected = plot.position(0.0, celsius + _ZERO_CELSIUS_K).y()
        assert center.y() == pytest.approx(expected, abs=1.0)
    for seconds, center in below[1:-1]:
        assert center.x() == pytest.approx(plot.position(seconds, 300.0).x(), abs=1.0)
    plot.deleteLater()


def test_each_curve_carries_its_number(
    qapp: QApplication, written: list[tuple[str, QPointF]]
) -> None:
    curves = _made_up(3)
    plot = _plot(curves, 900, 600)
    plot.grab()
    area = plot.plot_area()
    for number, curve in enumerate(curves, start=1):
        (center,) = [
            place for text, place in written if text == str(number) and area.contains(place)
        ]
        distances = [
            abs(plot.position(time_s, kelvin).x() - center.x())
            + abs(plot.position(time_s, kelvin).y() - center.y())
            for time_s, kelvin in zip(curve.times_s, curve.temperature_k, strict=True)
        ]
        assert min(distances) <= 1.0
    plot.deleteLater()


@pytest.mark.parametrize("scale", [1.0, 2.0])
def test_the_smallest_plot_has_two_temperatures(qapp: QApplication, scale: float) -> None:
    times = np.linspace(0.0, 5.0, 50)
    rng = np.random.default_rng(3)
    plot = _plot(_made_up(1), 240, 140)
    font = plot.font()
    font.setPointSizeF(font.pointSizeF() * scale)
    plot.setFont(font)
    for low, span in zip(rng.uniform(300, 1500, 50), rng.uniform(2, 900, 50), strict=True):
        plot.set_curves([ThermocoupleCurve("T", True, times, low + span * times / 5.0)])
        assert len(plot._temperature_ticks()) >= 2
        assert len(set(plot._tick_texts(plot._temperature_ticks()))) >= 2
    plot.deleteLater()


def test_the_plot_follows_the_palette(qapp: QApplication) -> None:
    from PySide6.QtGui import QColor, QPalette

    plot = _plot(_made_up(1), 400, 300)
    plot.show()  # a hidden widget is resized, and so drawn again, by every grab
    qapp.processEvents()
    colors = []
    for name in ("#ffffff", "#191919"):
        palette = plot.palette()
        palette.setColor(QPalette.ColorRole.Base, QColor(name))
        plot.setPalette(palette)
        colors.append(plot.grab().toImage().pixelColor(398, 298).name())
    assert colors == ["#ffffff", "#191919"]
    plot.deleteLater()


@pytest.mark.parametrize("scale", [1.0, 1.5, 2.0])
def test_a_larger_font_cuts_no_value_of_the_table(qapp: QApplication, scale: float) -> None:
    from mrfoundry.app.thermocouple_curves import ThermocoupleTable

    table = ThermocoupleTable()
    times = np.arange(400, dtype=np.float64) * 0.0123457
    table.set_curves([ThermocoupleCurve("T", True, times, 1000.0 + times)])
    font = table.font()
    font.setPointSizeF(font.pointSizeF() * scale)
    table.setFont(font)  # while the curves are shown
    model = table.model()
    for column in range(model.columnCount()):
        for row in range(model.rowCount()):
            needed = table.sizeHintForIndex(model.index(row, column))
            assert table.columnWidth(column) >= needed.width()
            assert table.rowHeight(row) >= needed.height()
    table.deleteLater()


def test_forty_curves_have_forty_lines(qapp: QApplication) -> None:
    from PySide6.QtGui import QColor, QPalette

    from mrfoundry.app.thermocouple_curves import _curve_pen

    light, dark = QPalette(), QPalette()
    light.setColor(QPalette.ColorRole.Base, QColor("white"))
    dark.setColor(QPalette.ColorRole.Base, QColor("#191919"))
    for palette in (light, dark):
        pens = [_curve_pen(number, palette) for number in range(40)]
        looks = {(pen.color().name(), tuple(pen.dashPattern())) for pen in pens}
        assert len(looks) == 40
        # Without the color, a curve still differs from the next ones.
        dashes = [(pen.style(), tuple(pen.dashPattern())) for pen in pens]
        assert all(len(set(dashes[first : first + 5])) == 5 for first in range(36))
    assert _curve_pen(0, light).color() != _curve_pen(0, dark).color()


# -- the window ----------------------------------------------------------------------------


def test_the_tabs_show_one_part_at_a_time(
    qapp: QApplication, make_window: Callable[..., SolidificationResultsWindow], results: Path
) -> None:
    window = make_window(view_3d=True)
    assert not window.tabs.isEnabled()
    # Not shown: the Windows CI runners cannot create the OpenGL context of a shown 3D view.
    assert window_tests._open(qapp, window, results)
    assert window.tabs.isEnabled()
    qapp.processEvents()  # the layout shows a new player
    assert [window.tabs.tabText(tab) for tab in range(window.tabs.count())] == [
        *("3D view", "Temperature curves", "Curve values", "Last to freeze")
    ]
    assert window.plotter is not None
    parts = {
        _VIEW: window.plotter,
        _CURVES: window.curves_page,
        _VALUES: window.values_table,
        _PLACES: window.places_page,
    }
    for current in (_VIEW, _CURVES, _VALUES, _PLACES, _VIEW):
        window.tabs.setCurrentIndex(current)
        assert [tab for tab, part in parts.items() if not part.isHidden()] == [current]
        assert window.no_curves_label.isHidden()
        assert window.player is not None
        assert not window.player.isHidden()
        assert not window.warnings_text.isHidden()


def test_the_marker_and_the_values_follow_the_player(
    window: SolidificationResultsWindow, in_file: tuple[NDArray[np.float64], NDArray[np.float64]]
) -> None:
    times, kelvin = in_file
    player = window.player
    assert player is not None
    shown = []
    for frame in (0, 2, 1):
        player.set_frame(frame)
        time_s = _frame_time_s(window)
        assert window.curves_page.plot.marker_time_s == time_s
        row = max(i for i, recorded in enumerate(times) if recorded <= time_s * (1 + 1e-9))
        assert window.values_table.marked_row == window.values_table.currentIndex().row() == row
        celsius = [f"{value - _ZERO_CELSIUS_K:.1f}" for value in kelvin[:, row]]
        assert _items(window) == [
            f"1: {celsius[0]} °C, middle of the block",
            f"2: {celsius[1]} °C (voxel), <b>sand & block</b>",
            f"3: {celsius[2]} °C (voxel), on the wall",
        ]
        recorded_s = window.curves_page.time_label.text().split(" at ")[1].removesuffix(" s:")
        assert float(recorded_s) == pytest.approx(times[row], rel=1e-5)
        shown.append(row)
    assert len(set(shown)) == 3
    # Another quantity keeps the time.
    window.quantity_combo.setCurrentIndex(1)
    assert window.curves_page.plot.marker_time_s == _frame_time_s(window)
    assert window.values_table.marked_row == shown[-1]
    assert window.player is not None
    window.player.set_frame(2)
    assert window.values_table.marked_row == shown[1]


def _on_event(widget: QWidget, kind: QEvent.Type, call: Callable[[Any], object]) -> QObject:
    """Call ``call`` with each event ``kind`` of ``widget``, as long as the result is kept."""
    from PySide6.QtCore import QObject

    class Watcher(QObject):
        def eventFilter(self, watched: QObject, event: QEvent) -> bool:
            if event.type() == kind:
                call(event)
            return super().eventFilter(watched, event)

    watcher = Watcher()
    widget.installEventFilter(watcher)
    return watcher


def test_the_plot_shows_the_curves_of_the_file_opened_in_another_tab(
    qapp: QApplication, window: SolidificationResultsWindow, other: Path
) -> None:
    from PySide6.QtCore import QEvent
    from PySide6.QtGui import QImage

    plot = window.curves_page.plot

    def pictures() -> tuple[QImage, QImage]:
        """The plot of the window, and a new plot of the same curves."""
        window.tabs.setCurrentIndex(_CURVES)
        qapp.processEvents()
        assert plot.isVisible()
        assert window._playback is not None
        new = _plot(list(window._playback.thermocouples), plot.width(), plot.height())
        new.setPalette(plot.palette())
        new.setFont(plot.font())
        new.set_marker(_frame_time_s(window))
        # The grab of a widget without a parent can have another image format.
        shown, expected = (
            widget.grab().toImage().convertToFormat(QImage.Format.Format_RGB32)
            for widget in (plot, new)
        )
        new.deleteLater()
        return shown, expected

    first, first_new = pictures()
    assert first == first_new
    # A new size draws the plot again as well, so the size must stay for the comparison to show
    # something. With the curves in view, the layout resizes the plot when a file is opened.
    resized: list[bool] = []
    watcher = _on_event(plot, QEvent.Type.Resize, lambda _event: resized.append(True))
    window.tabs.setCurrentIndex(_VIEW)
    qapp.processEvents()
    assert window_tests._open(qapp, window, other)
    qapp.processEvents()  # the layout shows a new player
    second, second_new = pictures()
    plot.removeEventFilter(watcher)
    assert not resized
    assert first_new != second_new
    assert second == second_new


def test_another_frame_paints_the_visible_plot_again(
    qapp: QApplication, window: SolidificationResultsWindow
) -> None:
    from PySide6.QtCore import QEvent, QPointF

    plot = window.curves_page.plot
    painted_at_s: list[float] = []

    def note(event: QPaintEvent) -> None:
        """Keep the time of the marker if the marker is in the painted region."""
        time_s = plot.marker_time_s
        assert time_s is not None
        place = QPointF(plot.position(time_s, 300.0).x(), plot.plot_area().center().y())
        if event.region().contains(place.toPoint()):
            painted_at_s.append(time_s)

    watcher = _on_event(plot, QEvent.Type.Paint, note)
    # No grab() here: it paints the plot itself.
    window.tabs.setCurrentIndex(_CURVES)
    window_tests._wait(qapp, lambda: bool(painted_at_s))
    qapp.processEvents()
    assert window.player is not None
    for frame in (1, 2):
        painted_at_s.clear()
        window.player.set_frame(frame)
        time_s = _frame_time_s(window)
        window_tests._wait(qapp, lambda time_s=time_s: time_s in painted_at_s)
    plot.removeEventFilter(watcher)


def test_each_name_in_the_list_has_a_sample_of_its_line(
    qapp: QApplication, window: SolidificationResultsWindow, other: Path
) -> None:
    from PySide6.QtGui import QPalette

    from mrfoundry.app.thermocouple_curves import _curve_pen

    page = window.curves_page
    background = page.palette().color(QPalette.ColorRole.Base).name()
    colors = [_curve_pen(number, page.palette()).color().name() for number in range(len(_POINTS))]
    assert len(set(colors)) == len(_POINTS)

    def assert_samples() -> None:
        assert page.curve_list.count() == len(_POINTS)
        for number, color in enumerate(colors):
            icon = page.curve_list.item(number).icon()
            assert not icon.isNull()
            image = icon.pixmap(page.curve_list.iconSize()).toImage()
            drawn = {
                image.pixelColor(column, row).name()
                for column in range(image.width())
                for row in range(image.height())
            }
            assert drawn == {background, color}

    assert_samples()
    assert window_tests._open(qapp, window, other)  # fills the list again
    assert_samples()


def test_the_table_has_every_recorded_value(
    window: SolidificationResultsWindow, in_file: tuple[NDArray[np.float64], NDArray[np.float64]]
) -> None:
    from PySide6.QtCore import Qt

    times, kelvin = in_file
    model = window.values_table.model()
    assert (model.rowCount(), model.columnCount()) == (len(times), 1 + len(_POINTS))
    titles = [
        model.headerData(column, Qt.Orientation.Horizontal) for column in range(1 + len(_POINTS))
    ]
    assert titles == [
        "Time [s]",
        "1: middle of the block [°C]",
        "2 (voxel): <b>sand & block</b> [°C]",
        "3 (voxel): on the wall [°C]",
    ]
    tip = model.headerData(2, Qt.Orientation.Horizontal, Qt.ItemDataRole.ToolTipRole)
    assert "&lt;b&gt;" in tip
    for row in range(len(times)):
        assert float(_cell(window, row, 0)) == pytest.approx(times[row], rel=1e-5)
        for number in range(len(_POINTS)):
            expected = f"{kelvin[number][row] - _ZERO_CELSIUS_K:.1f}"
            assert _cell(window, row, number + 1) == expected
    shown_times = [_cell(window, row, 0) for row in range(len(times))]
    assert len(set(shown_times)) == len(times)
    pointers = [
        str(model.headerData(row, Qt.Orientation.Vertical)).strip() for row in range(len(times))
    ]
    assert [row for row, text in enumerate(pointers) if text] == [window.values_table.marked_row]


def test_a_focused_table_stays_where_the_user_reads(
    qapp: QApplication, window: SolidificationResultsWindow
) -> None:
    window_tests._shown(qapp, window)
    window.tabs.setCurrentIndex(_VALUES)
    table = window.values_table
    table.setFocus()
    table.setCurrentIndex(table.model().index(3, 1))
    assert window.player is not None
    window.player.set_frame(2)
    assert table.currentIndex().row() == 3
    assert table.marked_row != 3


def test_a_voxel_value_is_explained_and_the_warnings_stay(
    qapp: QApplication, window: SolidificationResultsWindow, results: Path, without: Path
) -> None:
    result = load_solidification_result(results)
    placement = [
        warning.message
        for warning in result.warnings
        if warning.quantity in ("thermocouple_on_contact", "thermocouple_near_contact")
    ]
    assert len(placement) == 2
    for tab in (_VIEW, _CURVES, _VALUES):
        window.tabs.setCurrentIndex(tab)
        assert not window.warnings_text.isHidden()
        assert all(message in window.warnings_text.toPlainText() for message in placement)
        assert 'marked "voxel" show the temperature of the voxel' in window.notes_label.text()
    assert window_tests._open(qapp, window, without)
    assert '"voxel"' not in window.notes_label.text()


def test_a_file_without_thermocouples_says_so(
    qapp: QApplication, window: SolidificationResultsWindow, results: Path, without: Path
) -> None:
    window.tabs.setCurrentIndex(_CURVES)
    assert window_tests._open(qapp, window, without)
    assert window.tabs.currentIndex() == _CURVES
    for tab in (_CURVES, _VALUES):
        window.tabs.setCurrentIndex(tab)
        assert window.no_curves_label.isVisible()
        assert window.no_curves_label.text().startswith("The file has no thermocouples.")
        assert window.curves_page.isHidden()
        assert window.values_table.isHidden()
    assert window.values_table.model().rowCount() == 0
    window.tabs.setCurrentIndex(_VIEW)
    assert window.no_curves_label.isHidden()
    # The next file has curves again, in the tab that is open.
    window.tabs.setCurrentIndex(_CURVES)
    assert window_tests._open(qapp, window, results)
    assert window.curves_page.isVisible()
    assert window.no_curves_label.isHidden()


def test_a_result_that_cannot_be_drawn_leaves_the_open_curves(
    qapp: QApplication,
    window: SolidificationResultsWindow,
    without: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from mrfoundry.app.time_series_view import TimeSeriesView

    assert window.player is not None
    window.player.set_frame(1)
    before, row = _items(window), window.values_table.marked_row
    calls: list[object] = []

    def fail_once(*args: Any) -> TimeSeriesView:
        calls.append(args)
        if len(calls) == 1:
            raise MemoryError
        return TimeSeriesView(*args)

    monkeypatch.setattr("mrfoundry.app.solidification_results_window.TimeSeriesView", fail_once)
    assert not window_tests._open(qapp, window, without)
    assert _items(window) == before
    assert window.values_table.marked_row == row


def test_the_curves_follow_the_language(
    qapp: QApplication, window: SolidificationResultsWindow, switcher: LanguageSwitcher
) -> None:
    from PySide6.QtCore import Qt

    assert window.player is not None
    window.player.set_frame(1)
    english = _items(window)[1]
    switcher.set_language("pl")
    qapp.processEvents()
    assert [window.tabs.tabText(tab) for tab in range(3)] == [
        *("Widok 3D", "Krzywe temperatury", "Wartości krzywych")
    ]
    polish = _items(window)[1]
    assert polish == english.replace(".", ",").replace("voxel", "woksel")
    assert "," in _cell(window, 1, 1)
    title = window.values_table.model().headerData(2, Qt.Orientation.Horizontal)
    assert title == "2 (woksel): <b>sand & block</b> [°C]"
    plot = window.curves_page.plot
    assert (plot.temperature_title(), plot.time_title()) == ("Temperatura [°C]", "Czas [s]")
    assert "„woksel”" in window.notes_label.text()


def test_tab_reaches_the_curves_between_the_tabs_and_the_player(
    qapp: QApplication, window: SolidificationResultsWindow
) -> None:
    page = window.curves_page
    parts: dict[int, list[QWidget]] = {
        _CURVES: [page.curve_list, page.load_button],
        _VALUES: [window.values_table],
    }
    for tab, part in parts.items():
        window.tabs.setCurrentIndex(tab)
        for quantity in (0, 1):
            window.quantity_combo.setCurrentIndex(quantity)
            qapp.processEvents()  # the layout shows a new player
            assert window.player is not None
            stops = window_tests._tab_stops(window)
            place = stops.index(window.tabs)
            expected = [window.tabs, *part, window.player.slider]
            assert stops[place : place + len(expected)] == expected
        assert part[0].accessibleName()


@pytest.mark.parametrize("view_3d", [False, pytest.param(True, marks=_needs_opengl)])
@pytest.mark.parametrize("language", ["en", "pl"])
@pytest.mark.parametrize("scale", [1.0, 1.25])
def test_no_tab_makes_the_window_too_high_or_wide(
    qapp: QApplication,
    make_window: Callable[..., SolidificationResultsWindow],
    switcher: LanguageSwitcher,
    results: Path,
    without: Path,
    monkeypatch: pytest.MonkeyPatch,
    language: str,
    scale: float,
    view_3d: bool,
) -> None:
    from mrfoundry.app.solidification_series import load_playback

    file = [results]

    def read(_path: Path) -> SolidificationPlayback:
        return load_playback(file[0])

    monkeypatch.setattr("mrfoundry.app.solidification_results_window.load_playback", read)
    switcher.set_language(language)
    window = make_window(view_3d=view_3d)
    font = window.font()
    font.setPointSizeF(font.pointSizeF() * scale)
    window.setFont(font)
    window.show()
    for file[0] in (results, without):
        assert window_tests._open(qapp, window, results.with_name("copy of the cover " * 8))
        widths = set()
        for tab in (_VIEW, _CURVES, _VALUES):
            window.tabs.setCurrentIndex(tab)
            width_px, height_px = window_tests._smallest(qapp, window)
            widths.add(width_px)
            assert height_px <= 720
            window_tests._assert_texts_are_whole(window)
            label = window.no_curves_label
            assert label.isHidden() or label.height() >= label.heightForWidth(label.width())
            assert window.warnings_text.height() >= 40
        assert len(widths) == 1


def test_a_long_run_does_not_make_a_frame_slower(qapp: QApplication) -> None:
    """Moving the marker draws no curve again, and the table asks only for the rows it shows."""
    from mrfoundry.app import thermocouple_curves
    from mrfoundry.app.thermocouple_curves import ThermocoupleCurvesPage, ThermocoupleTable

    times = np.linspace(0.0, 1.0e4, 200_001)
    curves = [
        ThermocoupleCurve(f"T{number}", True, times, 900.0 + number * np.exp(-times / 1000.0))
        for number in range(5)
    ]
    page, table = ThermocoupleCurvesPage(), ThermocoupleTable()
    drawn: list[int] = []
    asked: list[int] = []
    original_points, original_text = (
        thermocouple_curves.drawn_points,
        thermocouple_curves.celsius_text,
    )

    def count_points(*args: Any) -> NDArray[np.intp]:
        chosen = original_points(*args)
        drawn.append(len(chosen))
        return chosen

    def count_texts(kelvin: float, point: str) -> str:
        asked.append(1)
        return original_text(kelvin, point)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(thermocouple_curves, "drawn_points", count_points)
        patch.setattr(thermocouple_curves, "celsius_text", count_texts)
        for widget in (page, table):
            widget.resize(800, 400)
            widget.show()
            widget.set_curves(curves)
            widget.grab()
        assert drawn
        assert max(drawn) <= 4 * 800 * page.devicePixelRatioF()
        drawn.clear()
        asked.clear()
        for time_s in (1.0, 5000.0, 1.0e4):
            page.set_time(time_s)
            table.set_time(time_s)
            page.plot.grab()
            table.grab()
        assert not drawn
        assert len(asked) < 5000
    page.deleteLater()
    table.deleteLater()
