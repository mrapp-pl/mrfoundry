"""Title and tick labels of the color legend: values, decimal separator, narrow views."""

import itertools
import os
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING

import numpy as np
import pytest
import pyvista as pv
from vtkmodules.vtkRenderingAnnotation import vtkScalarBarActor
from vtkmodules.vtkRenderingCore import vtkRenderer, vtkRenderWindow, vtkTextActor

from mrfoundry.app.legend_labels import (
    LEGEND_LABEL_COUNT,
    LEGEND_LABEL_COUNTS,
    LEGEND_LABEL_FORMAT,
    LEGEND_LABEL_GAP_PX,
    LEGEND_LABEL_MAX_DECIMALS,
    LEGEND_LABEL_MIN_SPACING_PX,
    LEGEND_POSITION,
    LEGEND_SIZE,
    LEGEND_TITLE_MARGIN_PX,
    LEGEND_TITLE_MAX_LINES,
    legend_label_format,
    legend_tick_actors,
    legend_tick_actors_fitted,
    legend_tick_texts,
    legend_title_fitted,
)

if TYPE_CHECKING:
    from PySide6.QtWidgets import QApplication

    from mrfoundry.app.main_window import MainWindow

_FORMAT = "%.1f"
_POSITION = (0.25, 0.04)
_SIZE = (0.5, 0.07)
_LABEL_FONT_SIZE = 18


def test_tick_texts_in_english_and_polish() -> None:
    assert legend_tick_texts(0.0, 50.0, 5, _FORMAT) == ["0.0", "12.5", "25.0", "37.5", "50.0"]
    assert legend_tick_texts(0.0, 50.0, 5, _FORMAT, ".") == ["0.0", "12.5", "25.0", "37.5", "50.0"]
    assert legend_tick_texts(0.0, 50.0, 5, _FORMAT, ",") == ["0,0", "12,5", "25,0", "37,5", "50,0"]


def test_tick_texts_round_as_vtk_printed_them() -> None:
    # The labels VTK 9.7 drew with LabelFormat "%.1f" and 5 labels over 0 to 23.45 mm.
    assert legend_tick_texts(0.0, 23.45, 5, _FORMAT) == ["0.0", "5.9", "11.7", "17.6", "23.4"]
    assert legend_tick_texts(0.0, 23.45, 5, _FORMAT, ",") == [
        "0,0",
        "5,9",
        "11,7",
        "17,6",
        "23,4",
    ]


def _labels(high: float, count: int = LEGEND_LABEL_COUNT) -> list[str]:
    """Return the Polish labels the main window draws over 0 to ``high`` mm."""
    return legend_tick_texts(0.0, high, count, legend_label_format(0.0, high), ",")


def test_short_ranges_get_enough_decimals_that_neighbors_differ() -> None:
    # One decimal printed 0,0 0,1 0,1 0,2 0,3 and five times 0,0 for these ranges.
    assert _labels(0.3) == ["0,00", "0,07", "0,15", "0,22", "0,30"]
    assert _labels(0.04) == ["0,00", "0,01", "0,02", "0,03", "0,04"]
    assert _labels(0.004) == ["0,000", "0,001", "0,002", "0,003", "0,004"]


def test_ranges_one_decimal_resolves_keep_one_decimal() -> None:
    assert legend_label_format(0.0, 38.26) == LEGEND_LABEL_FORMAT == "%.1f"
    assert _labels(38.26) == ["0,0", "9,6", "19,1", "28,7", "38,3"]
    assert legend_label_format(0.0, 0.4) == "%.1f"
    assert legend_label_format(0.0, 1000.0) == "%.1f"


@pytest.mark.parametrize(
    "high", [4e-6, 1e-5, 0.000123, 0.0071, 0.05, 0.1, 0.25, 0.3, 0.39, 0.4, 0.8, 2.0, 38.26]
)
@pytest.mark.parametrize("count", LEGEND_LABEL_COUNTS)
def test_neighboring_labels_always_differ(high: float, count: int) -> None:
    # The format is chosen for the most labels; fewer labels of the fitting keep it.
    texts = legend_tick_texts(0.0, high, count, legend_label_format(0.0, high))
    assert all(left != right for left, right in itertools.pairwise(texts)), texts
    assert not any("e" in text.lower() for text in texts), texts


def _polish_labels(low: float, high: float, count: int = LEGEND_LABEL_COUNT) -> list[str]:
    """Return the Polish labels over ``low`` to ``high`` in the format chosen for them."""
    return legend_tick_texts(low, high, count, legend_label_format(low, high), ",")


@pytest.mark.parametrize(
    ("low", "high", "expected"),
    [
        # One decimal printed -0,0 0,0 0,1 0,2 0,3: zero twice, once with a minus sign.
        (-0.04, 0.28, ["-0,04", "0,04", "0,12", "0,20", "0,28"]),
        # One decimal printed -0,0 0,2 0,5 0,7 1,0 for a range a rounding error below 0.
        (-1e-12, 1.0, ["0,0", "0,2", "0,5", "0,7", "1,0"]),
        # Two decimals printed -0,00 0,00 0,01 0,02 0,03.
        (-0.004, 0.028, ["-0,004", "0,004", "0,012", "0,020", "0,028"]),
    ],
)
def test_ranges_starting_just_below_zero_label_zero_once_and_unsigned(
    low: float, high: float, expected: list[str]
) -> None:
    texts = _polish_labels(low, high)
    assert texts == expected
    assert all(left != right for left, right in itertools.pairwise(texts)), texts
    for count in LEGEND_LABEL_COUNTS:
        assert not any(
            text.startswith("-") and float(text.replace(",", ".")) == 0.0
            for text in _polish_labels(low, high, count)
        )


def test_tick_texts_never_sign_a_zero() -> None:
    # A value that rounds to zero is labeled zero in every format, as is zero itself.
    assert legend_tick_texts(-0.04, 0.0, 2, _FORMAT) == ["0.0", "0.0"]
    assert legend_tick_texts(-0.004, 0.004, 3, "%.2f", ",") == ["0,00", "0,00", "0,00"]
    assert legend_tick_texts(-0.0, -0.0, 2, _FORMAT) == ["0.0", "0.0"]
    assert legend_tick_texts(-0.06, 0.0, 2, _FORMAT) == ["-0.1", "0.0"]


def test_fewer_label_counts_label_ticks_of_the_first_count() -> None:
    # legend_label_format chooses its format for the first count only; that is enough
    # because the ticks of every other count are among the first count's ticks.
    first, *others = LEGEND_LABEL_COUNTS
    assert first == LEGEND_LABEL_COUNT
    for count in others:
        assert (first - 1) % (count - 1) == 0, count


def test_label_format_never_exceeds_its_decimals() -> None:
    # A range below what the most decimals resolve, an empty one and a broken one.
    assert legend_label_format(0.0, 1e-9) == f"%.{LEGEND_LABEL_MAX_DECIMALS}f"
    assert legend_label_format(0.0, 0.0) == LEGEND_LABEL_FORMAT
    assert legend_label_format(0.0, float("nan")) == LEGEND_LABEL_FORMAT
    assert legend_label_format(0.0, float("inf")) == LEGEND_LABEL_FORMAT
    with pytest.raises(ValueError, match="at least 2"):
        legend_label_format(0.0, 1.0, 1)


def test_tick_texts_need_two_labels() -> None:
    with pytest.raises(ValueError, match="at least 2"):
        legend_tick_texts(0.0, 1.0, 1, _FORMAT)


def _bar() -> vtkScalarBarActor:
    bar = vtkScalarBarActor()
    bar.SetOrientationToHorizontal()
    bar.GetLabelTextProperty().SetFontSize(_LABEL_FONT_SIZE)
    return bar


def _anchor(actor: vtkTextActor) -> tuple[float, float]:
    """Return the tick a label hangs from, in fractions of the view."""
    tick = actor.GetPositionCoordinate().GetReferenceCoordinate()
    assert tick.GetCoordinateSystemAsString() == "Normalized Viewport"
    x, y, _z = tick.GetValue()
    return x, y


def test_tick_actors_replace_the_bar_labels() -> None:
    bar = _bar()
    assert bar.GetDrawTickLabels()
    texts = ["0,0", "12,5", "25,0", "37,5", "50,0"]

    actors = legend_tick_actors(bar, texts, _POSITION, _SIZE)

    assert not bar.GetDrawTickLabels()
    assert [actor.GetInput() for actor in actors] == texts
    for index, actor in enumerate(actors):
        x, y = _anchor(actor)
        assert x == pytest.approx(_POSITION[0] + _SIZE[0] * index / 4)
        assert y == pytest.approx(_POSITION[1])
        offset = actor.GetPositionCoordinate()
        assert offset.GetCoordinateSystemAsString() == "Display"
        assert offset.GetValue() == (0.0, -LEGEND_LABEL_GAP_PX, 0.0)
        prop = actor.GetTextProperty()
        assert prop.GetFontSize() == _LABEL_FONT_SIZE
        assert prop.GetVerticalJustificationAsString() == "Top"
        assert actor.GetTextScaleMode() == vtkTextActor.TEXT_SCALE_MODE_NONE
    justifications = [actor.GetTextProperty().GetJustificationAsString() for actor in actors]
    assert justifications == ["Left", "Centered", "Centered", "Centered", "Right"]


def test_tick_actors_need_two_labels() -> None:
    with pytest.raises(ValueError, match="at least 2"):
        legend_tick_actors(_bar(), ["1,0"], _POSITION, _SIZE)


# 3D view sizes in pixels: about the smallest usable window, the default window and a
# large one; and the DPI of a 100 % and a 125 % to 150 % display (pyvistaqt sets 72 dpi
# times the device pixel ratio).
_VIEW_SIZES_PX = [(600, 400), (1015, 818), (1350, 900)]
_DPIS = [72, 108]
_MIN_MARGIN_PX = 4
_MIN_GAP_PX = 3
_TITLES = ["Distance to the surface [mm]", "Odległość od powierzchni [mm]"]
_DECIMAL_POINTS = [".", ","]
_LONGEST_RANGE_MM = (0.0, 123.45)

Box = tuple[float, float, float, float]
"""A box in display pixels: (x_min, x_max, y_min, y_max), y growing upward."""


def _label_boxes(actors: list[vtkTextActor], renderer: vtkRenderer) -> list[Box]:
    boxes: list[Box] = []
    for actor in actors:
        box = [0.0] * 4
        actor.GetBoundingBox(renderer, box)
        x, y = actor.GetPositionCoordinate().GetComputedDisplayValue(renderer)
        boxes.append((box[0] + x, box[1] + x, box[2] + y, box[3] + y))
    return boxes


def _rendered_image(plotter: pv.Plotter) -> np.ndarray:
    plotter.render()
    image = plotter.screenshot(None, return_img=True)
    assert image is not None
    return np.asarray(image, dtype=int)


def _overlap(first: Box, second: Box) -> bool:
    return (
        first[0] < second[1]
        and second[0] < first[1]
        and first[2] < second[3]
        and second[2] < first[3]
    )


@pytest.mark.parametrize("dpi", _DPIS)
@pytest.mark.parametrize("view_size", _VIEW_SIZES_PX)
def test_tick_labels_sit_below_the_color_strip_inside_the_view(
    view_size: tuple[int, int], dpi: int
) -> None:
    # VTK draws the title above the strip of a horizontal bar, so labels below the strip
    # can never touch it. Text sizes need a window but no rendering (no OpenGL context).
    window = vtkRenderWindow()
    window.SetOffScreenRendering(True)
    window.SetSize(*view_size)
    window.SetDPI(dpi)
    renderer = vtkRenderer()
    window.AddRenderer(renderer)
    bar = _bar()
    bar.GetLabelTextProperty().SetFontSize(pv.global_theme.font.label_size)
    assert bar.GetTextPosition() == vtkScalarBarActor.SucceedScalarBar
    texts = legend_tick_texts(*_LONGEST_RANGE_MM, LEGEND_LABEL_COUNT, LEGEND_LABEL_FORMAT)

    actors = legend_tick_actors(bar, texts, LEGEND_POSITION, LEGEND_SIZE)

    strip_bottom_px = LEGEND_POSITION[1] * view_size[1]
    for text, box in zip(texts, _label_boxes(actors, renderer), strict=True):
        assert box[3] <= strip_bottom_px - 1, f"label {text} touches the color strip"
        assert box[2] >= _MIN_MARGIN_PX, f"label {text} leaves the bottom of the view"
        assert box[0] >= 0, f"label {text} leaves the left of the view"
        assert box[1] <= view_size[0], f"label {text} leaves the right of the view"


@pytest.mark.skipif(
    sys.platform == "win32" and "CI" in os.environ,
    reason="the Windows CI runners cannot create a VTK OpenGL context",
)
@pytest.mark.parametrize("dpi", _DPIS)
@pytest.mark.parametrize("view_size", _VIEW_SIZES_PX)
def test_rendered_legend_title_does_not_touch_the_tick_labels(
    view_size: tuple[int, int], dpi: int
) -> None:
    for legend_title, decimal_point in zip(_TITLES, _DECIMAL_POINTS, strict=True):
        plotter = pv.Plotter(off_screen=True, window_size=list(view_size))
        try:
            render_window = plotter.render_window
            assert render_window is not None
            render_window.SetDPI(dpi)
            image = pv.ImageData(dimensions=(4, 4, 1))
            image["distance_mm"] = np.linspace(*_LONGEST_RANGE_MM, image.n_points)
            # The legend as the main window draws it.
            plotter.add_mesh(
                image,
                scalar_bar_args={
                    "title": legend_title,
                    "n_labels": LEGEND_LABEL_COUNT,
                    "fmt": LEGEND_LABEL_FORMAT,
                    "vertical": False,
                    "position_x": LEGEND_POSITION[0],
                    "position_y": LEGEND_POSITION[1],
                    "width": LEGEND_SIZE[0],
                    "height": LEGEND_SIZE[1],
                },
            )
            bar = next(iter(plotter.scalar_bars.values()))
            texts = legend_tick_texts(
                *_LONGEST_RANGE_MM, LEGEND_LABEL_COUNT, LEGEND_LABEL_FORMAT, decimal_point
            )
            actors = legend_tick_actors(bar, texts, LEGEND_POSITION, LEGEND_SIZE)
            for actor in actors:
                plotter.renderer.add_actor(actor, reset_camera=False, render=False)
            # The title actor of a scalar bar is not public: find its pixels as the
            # difference between renders with and without the title.
            with_title = _rendered_image(plotter)
            bar.GetTitleTextProperty().SetOpacity(0.0)
            without_title = _rendered_image(plotter)
            rows, columns = np.nonzero(np.abs(with_title - without_title).sum(axis=2))
            assert rows.size > 0, "the legend title is not drawn"
            height = with_title.shape[0]
            # Image rows grow downward, display y upward; a pixel spans [y, y + 1).
            # The title's ink, widened by the least gap wanted between title and labels.
            title: Box = (
                float(columns.min() - _MIN_GAP_PX),
                float(columns.max() + 1 + _MIN_GAP_PX),
                float(height - 1 - rows.max() - _MIN_GAP_PX),
                float(height - rows.min() + _MIN_GAP_PX),
            )
            assert title[3] <= view_size[1], "the title leaves the view"
            for text, box in zip(texts, _label_boxes(actors, plotter.renderer), strict=True):
                assert not _overlap(title, box), f"the title touches the label {text}"
        finally:
            plotter.close()


def _fitted_labels(
    view_size: tuple[int, int], dpi: int, decimal_point: str = "."
) -> tuple[list[str], list[Box]]:
    window = vtkRenderWindow()
    window.SetOffScreenRendering(True)
    window.SetSize(*view_size)
    window.SetDPI(dpi)
    renderer = vtkRenderer()
    window.AddRenderer(renderer)
    bar = _bar()
    bar.GetLabelTextProperty().SetFontSize(pv.global_theme.font.label_size)
    actors = legend_tick_actors_fitted(
        bar,
        *_LONGEST_RANGE_MM,
        LEGEND_LABEL_FORMAT,
        decimal_point,
        LEGEND_POSITION,
        LEGEND_SIZE,
        renderer,
    )
    return [str(actor.GetInput()) for actor in actors], _label_boxes(actors, renderer)


@pytest.mark.parametrize("decimal_point", _DECIMAL_POINTS)
@pytest.mark.parametrize("dpi", [72, 82, 108])
@pytest.mark.parametrize("view_size", [(450, 400), (300, 300)])
def test_narrow_view_drops_labels_so_none_overlap(
    view_size: tuple[int, int], dpi: int, decimal_point: str
) -> None:
    texts, boxes = _fitted_labels(view_size, dpi, decimal_point)

    low, high = _LONGEST_RANGE_MM
    ends = legend_tick_texts(low, high, 2, LEGEND_LABEL_FORMAT, decimal_point)
    assert texts[0] == ends[0]
    assert texts[-1] == ends[-1]
    assert len(texts) in LEGEND_LABEL_COUNTS
    for first, second in itertools.combinations(boxes, 2):
        assert not _overlap(first, second)
    for (_x0, right, _y0, _y1), (left, _x1, _y2, _y3) in itertools.pairwise(boxes):
        assert left - right >= LEGEND_LABEL_MIN_SPACING_PX


def test_narrow_view_keeps_fewer_labels_than_a_wide_one() -> None:
    narrow, _ = _fitted_labels((450, 400), 108)
    wide, _ = _fitted_labels((1350, 900), 72)

    assert len(wide) == LEGEND_LABEL_COUNT
    assert len(narrow) < LEGEND_LABEL_COUNT
    # The labels keep their values: both ends are still there.
    ends = legend_tick_texts(*_LONGEST_RANGE_MM, 2, LEGEND_LABEL_FORMAT)
    assert narrow[0] == ends[0]
    assert narrow[-1] == ends[-1]


def test_fitted_labels_need_a_count() -> None:
    with pytest.raises(ValueError, match="at least one"):
        legend_tick_actors_fitted(
            _bar(), 0.0, 1.0, _FORMAT, ".", _POSITION, _SIZE, vtkRenderer(), counts=()
        )


@pytest.mark.parametrize("scale", [1, 2])
@pytest.mark.parametrize("view_width", [40, 60, 90, 110])
def test_no_labels_where_not_even_two_fit(view_width: int, scale: int) -> None:
    # The two end labels were drawn over each other here.
    texts, _boxes = _fitted_labels((view_width * scale, 400 * scale), 72 * scale)
    assert texts == []


def _view(view_size: tuple[int, int], dpi: int) -> tuple[vtkRenderWindow, vtkRenderer]:
    window = vtkRenderWindow()
    window.SetOffScreenRendering(True)
    window.SetSize(*view_size)
    window.SetDPI(dpi)
    renderer = vtkRenderer()
    window.AddRenderer(renderer)
    return window, renderer


def _title_bar() -> vtkScalarBarActor:
    """Return a bar with the title font of the main window's legend."""
    bar = _bar()
    bar.GetTitleTextProperty().SetFontSize(pv.global_theme.font.title_size or _LABEL_FONT_SIZE)
    return bar


def _title_size_px(bar: vtkScalarBarActor, text: str, renderer: vtkRenderer) -> tuple[float, float]:
    actor = vtkTextActor()
    actor.SetInput(text)
    actor.SetTextScaleModeToNone()
    actor.GetTextProperty().ShallowCopy(bar.GetTitleTextProperty())
    box = [0.0] * 4
    actor.GetBoundingBox(renderer, box)
    return box[1] - box[0], box[3] - box[2]


def _fitted_title(title: str, view_size: tuple[int, int], dpi: int) -> str:
    _window, renderer = _view(view_size, dpi)
    return legend_title_fitted(_title_bar(), title, LEGEND_POSITION, LEGEND_SIZE, renderer)


@pytest.mark.parametrize("scale", [1, 1.5, 2])
@pytest.mark.parametrize("title", _TITLES)
def test_the_title_and_its_unit_fit_every_view_wider_than_the_unit(
    title: str, scale: float
) -> None:
    height = round(400 * scale)
    bar = _title_bar()
    # The unit alone needs about 47 px at scale 1; no text fits a narrower view.
    for view_width in range(60, 400, 10):
        width = round(view_width * scale)
        dpi = round(72 * scale)
        _window, renderer = _view((width, height), dpi)
        text = legend_title_fitted(bar, title, LEGEND_POSITION, LEGEND_SIZE, renderer)
        text_width, text_height = _title_size_px(bar, text, renderer)
        assert text_width <= width - 2 * LEGEND_TITLE_MARGIN_PX, (view_width, text)
        assert text_height <= (1 - LEGEND_POSITION[1] - LEGEND_SIZE[1]) * height
        assert text.endswith("[mm]"), (view_width, text)
        assert text.count("\n") < LEGEND_TITLE_MAX_LINES
        if view_width >= 160:
            assert text.replace("\n", " ") == title, view_width


@pytest.mark.parametrize("title", _TITLES)
def test_a_wide_view_keeps_the_title_on_one_line(title: str) -> None:
    assert _fitted_title(title, (600, 400), 72) == title


def test_a_narrow_view_wraps_and_then_shortens_the_title() -> None:
    title = _TITLES[0]
    assert "\n" in _fitted_title(title, (170, 400), 72)
    shortened = _fitted_title(title, (70, 400), 72)
    assert "\u2026" in shortened
    assert shortened.endswith("[mm]")
    # No room for anything: the unit is the last to go.
    assert _fitted_title(title, (10, 400), 72) == "[mm]"


def test_a_low_view_does_not_push_the_title_out_at_the_top() -> None:
    # One line of text fits above the bar here, but not two.
    text = _fitted_title(_TITLES[0], (170, 40), 72)
    assert "\n" not in text
    assert text.endswith("\u2026 [mm]")


def test_a_title_without_a_unit_is_shortened_too() -> None:
    shortened = _fitted_title("Temperature", (70, 400), 72)
    assert shortened.endswith("\u2026")
    assert "Temperature".startswith(shortened[:-1])
    assert _fitted_title("Temperature", (10, 400), 72) == "Temperature"


@pytest.mark.gui
@pytest.mark.skipif(sys.platform == "win32", reason="the unshown window has no 3D view size")
@pytest.mark.parametrize("language", ["en", "pl"])
def test_the_main_window_fits_the_legend_when_the_view_is_resized(
    qapp: "QApplication",
    tmp_path: Path,
    dispose_window: Callable[["QApplication", "MainWindow"], None],
    language: str,
) -> None:
    from PySide6.QtCore import QSettings

    from mrfoundry.app.main import create_main_window

    def wait_until(condition: Callable[[], bool]) -> bool:
        deadline = time.monotonic() + 60.0
        while not condition():
            if time.monotonic() > deadline:
                return False
            qapp.processEvents()
            time.sleep(0.001)
        return True

    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    window = create_main_window(qapp, settings, language=language)
    try:
        window.resize(1400, 900)
        window.show()
        finished: list[bool] = []
        window.analysis_finished.connect(finished.append)
        assert window.start_analysis()
        assert wait_until(lambda: bool(finished))
        title = window.legend_title()
        assert wait_until(lambda: window.shown_legend_title() == title)
        labels = window.shown_legend_labels()
        assert len(labels) == LEGEND_LABEL_COUNT
        plotter = window.plotter
        assert plotter is not None

        def resize_view(view_width: int) -> None:
            window.resize(window.width() - plotter.width() + view_width, 600)
            assert wait_until(lambda: plotter.width() == view_width)
            assert wait_until(lambda: not window._legend_refit_pending)

        resize_view(170)
        assert len(window.shown_legend_labels()) == 2
        wrapped = window.shown_legend_title()
        assert wrapped is not None
        assert wrapped != title
        assert wrapped.replace("\n", " ") == title

        resize_view(80)
        assert window.shown_legend_labels() == []
        shortened = window.shown_legend_title()
        assert shortened is not None
        assert "\u2026" in shortened
        assert shortened.endswith("[mm]")

        # A view without labels must still get them back.
        resize_view(1000)
        assert window.shown_legend_title() == title
        assert window.shown_legend_labels() == labels
    finally:
        window.set_language("en")
        dispose_window(qapp, window)
