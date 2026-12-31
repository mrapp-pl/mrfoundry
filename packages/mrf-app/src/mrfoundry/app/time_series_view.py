"""Play back a time series of scalar fields on a voxel grid in the 3D view.

A stored simulation result, such as the fill fraction during filling or the temperature
during solidification, is a sequence of frames: each frame has a time in seconds and one
scalar value per voxel of a :class:`~mrfoundry.mesh.VoxelGrid`. :class:`TimeSeriesSource`
is the interface the player reads them through; no file format is chosen here, and
:class:`InMemoryTimeSeries` holds frames that are already in memory (for tests and for
results computed in the same process).

:class:`TimeSeriesView` is the player: a timeline slider, a play/pause button, a speed
choice, a label with the current time and a label with the lowest and highest value of the
shown frame (:meth:`TimeSeriesView.frame_values_text`). It draws the voxels inside the solid in the
window's plotter (a ``QtInteractor``) with a color bar whose range is the range over all
frames (:func:`series_value_range`), so a color means the same value in every frame.
The title and the tick labels of the color bar are fitted to the 3D view
(:mod:`mrfoundry.app.legend_labels`), and in a low view the bar moves up to make room for the
labels below it, when the bar is drawn, when the view is resized or
shown, and when the texts change, never for a frame.
The casting can lie behind these texts, so they have a light background of their own. It keeps
them readable on every color and in every view, and the camera is left to the user.

A field that belongs to the whole run and not to a time is a series of one frame with a
:class:`StillPicture`: the controls are off and say why, and voxels of the solid without a value get
a color and a line that says what it means, instead of being transparent.

Values stay in SI units (rule 1): the time is shown in seconds and the values in the unit
the source gives. Numbers are formatted with
:func:`~mrfoundry.core.units.format_significant` and the decimal separator of the UI
language (:func:`~mrfoundry.app.number_text.localize_number`).
"""

from __future__ import annotations

import contextlib
import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from itertools import pairwise
from typing import TYPE_CHECKING, Any, Final, Protocol, cast, runtime_checkable

import numpy as np
import pyvista as pv
from numpy.typing import NDArray
from PySide6.QtCore import QEvent, QObject, QRect, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPixmap
from PySide6.QtWidgets import (
    QComboBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from mrfoundry.app.legend_labels import (
    LEGEND_LABEL_COUNT,
    LEGEND_LABEL_GAP_PX,
    LEGEND_POSITION,
    LEGEND_SIZE,
    legend_label_format,
    legend_tick_actors,
    legend_tick_actors_fitted,
    legend_tick_texts,
    legend_title_fitted,
)
from mrfoundry.app.number_text import C_DECIMAL_POINT, localize_number
from mrfoundry.app.side_panel import SelectableLabel
from mrfoundry.core.units import format_significant
from mrfoundry.mesh import VoxelGrid

if TYPE_CHECKING:
    from pyvistaqt import QtInteractor

__all__ = [
    "DEFAULT_FRAMES_PER_SECOND",
    "FRAMES_PER_SECOND_CHOICES",
    "SERIES_ARRAY",
    "InMemoryTimeSeries",
    "StillPicture",
    "TimeSeriesSource",
    "TimeSeriesView",
    "distinguishing_digits",
    "frame_interval_ms",
    "series_value_range",
    "shown_cells",
]

SERIES_ARRAY: Final = "time_series_value"
"""Name of the cell array that holds the values of the shown frame."""
FRAMES_PER_SECOND_CHOICES: Final = (1, 2, 5, 10, 25)
"""Playback speeds offered in the speed box, in frames per second of wall-clock time."""
DEFAULT_FRAMES_PER_SECOND: Final = 5
"""Playback speed chosen when the player opens."""
_FIRST_FRAME_NUMBER: Final = 1
"""Number of the first frame on the slider and in the line below it (counted from 1)."""
_MS_PER_S: Final = 1000
_VALUE_DIGITS: Final = 4
"""Fewest significant digits of the shown values (display only); the two ends of the color
range get more where they would otherwise read the same (:func:`distinguishing_digits`)."""
_TIME_DIGITS: Final = 6
"""Fewest significant digits of the shown frame time; a series whose neighboring frame
times would read the same with them gets more (:func:`distinguishing_digits`), so two
frames never show the same time."""
_MAX_DIGITS: Final = 17
"""Most significant digits ever shown: enough to tell any two different doubles apart."""
_COLORMAP: Final = "viridis"
_GAP_SAMPLE_PX: Final = 12
"""Width and height of the sample of the color of voxels without a value."""
_LABEL_MARGIN_PX: Final = 2
"""Least space between the tick labels of the color bar and the bottom of the 3D view."""
_HIGHEST_LEGEND_TOP: Final = 0.5
"""Highest top of the color strip, as a fraction of the 3D view, that makes room for the labels.

In a view so low that the strip would have to go higher, no tick is labeled."""
_LEGEND_TEXT_BACKGROUND_OPACITY: Final = 0.8
"""Opacity of the background of the color bar's texts.

The black texts are easy to read on it even over black, and the casting stays visible behind it.
"""
_UNLIMITED_HEIGHT_PX: Final = 10_000
"""Height to measure a wrapped text in: more than any text of the player needs."""
_EN_DASH: Final = "\N{EN DASH}"


@runtime_checkable
class TimeSeriesSource(Protocol):
    """A time series of scalar fields on one voxel grid, read frame by frame.

    Frames are numbered from 0 to :attr:`frame_count` - 1 in the order of their times.
    """

    @property
    def quantity(self) -> str:
        """Name of the quantity, e.g. ``"fill_fraction"`` or ``"temperature"``."""
        ...

    @property
    def unit(self) -> str:
        """SI unit of the values, e.g. ``"1"`` for a fraction or ``"K"`` for a temperature."""
        ...

    @property
    def grid(self) -> VoxelGrid:
        """The voxel grid of every frame; only the voxels of its mask are shown."""
        ...

    @property
    def frame_count(self) -> int:
        """Number of frames (may be 0)."""
        ...

    def frame_time_s(self, index: int) -> float:
        """Time of frame ``index`` in seconds."""
        ...

    def frame_values(self, index: int) -> NDArray[np.float64]:
        """Values of frame ``index``: an array of the grid's shape ``(nx, ny, nz)``.

        A NaN value marks a voxel without a value in that frame; it is drawn transparent.
        """
        ...


@dataclass(frozen=True)
class InMemoryTimeSeries:
    """A :class:`TimeSeriesSource` whose frames are arrays in memory.

    Raises:
        ValueError: the numbers of times and frames differ, a frame does not have the
            grid's shape, or the times are not finite and increasing.
    """

    quantity: str
    unit: str
    grid: VoxelGrid
    times_s: Sequence[float]
    frames: Sequence[NDArray[np.float64]] = field(repr=False)

    def __post_init__(self) -> None:
        times = tuple(float(t) for t in self.times_s)
        if len(times) != len(self.frames):
            raise ValueError(f"{len(times)} times but {len(self.frames)} frames")
        if not all(np.isfinite(times)):
            raise ValueError("frame times must be finite")
        if any(later <= earlier for earlier, later in pairwise(times)):
            raise ValueError("frame times must increase")
        frames = []
        for index, values in enumerate(self.frames):
            array = np.array(values, dtype=np.float64, copy=True)
            if array.shape != self.grid.mask.shape:
                raise ValueError(
                    f"frame {index} has shape {array.shape}, the grid {self.grid.mask.shape}"
                )
            array.flags.writeable = False
            frames.append(array)
        object.__setattr__(self, "times_s", times)
        object.__setattr__(self, "frames", tuple(frames))

    @property
    def frame_count(self) -> int:
        """Number of frames."""
        return len(self.frames)

    def frame_time_s(self, index: int) -> float:
        """Time of frame ``index`` in seconds."""
        return self.times_s[index]

    def frame_values(self, index: int) -> NDArray[np.float64]:
        """Values of frame ``index`` (read-only)."""
        return self.frames[index]


@dataclass(frozen=True)
class StillPicture:
    """How the player shows a series of one frame that belongs to the whole run, not to a time.

    The texts are asked for again after a change of the language.

    Attributes:
        reason: why there is nothing to play.
        gap_color: color of the voxels of the solid without a value; not one of the color bar.
        gap_meaning: what this color means.
        gap_count: the text about the number of these voxels, from it and the number of all voxels
            of the solid; asked for only when there are any.
    """

    reason: Callable[[], str]
    gap_color: str
    gap_meaning: Callable[[], str]
    gap_count: Callable[[int, int], str]


def series_value_range(source: TimeSeriesSource) -> tuple[float, float] | None:
    """Return the smallest and largest finite value inside the solid over all frames.

    ``None`` when there is no such value (no frames, an empty mask, or only NaN).
    """
    return _whole_range(_frame_ranges_and_gaps(source)[0])


def _frame_ranges_and_gaps(
    source: TimeSeriesSource,
) -> tuple[tuple[tuple[float, float] | None, ...], int]:
    """The smallest and largest finite value inside the solid of every frame, and the gaps.

    A frame without such a value has ``None``. The second part is the number of NaN values in
    the solid, summed over the frames.
    """
    mask = source.grid.mask
    ranges: list[tuple[float, float] | None] = []
    gaps = 0
    for index in range(source.frame_count):
        values = np.asarray(source.frame_values(index), dtype=np.float64)[mask]
        gaps += int(np.count_nonzero(np.isnan(values)))
        finite = values[np.isfinite(values)]
        ranges.append((float(finite.min()), float(finite.max())) if finite.size else None)
    return tuple(ranges), gaps


def _whole_range(ranges: Sequence[tuple[float, float] | None]) -> tuple[float, float] | None:
    """The range that holds all ``ranges``; ``None`` when there is none."""
    known = [ends for ends in ranges if ends is not None]
    if not known:
        return None
    return min(low for low, _high in known), max(high for _low, high in known)


def distinguishing_digits(values: Sequence[float], min_digits: int) -> int:
    """Return the fewest significant digits, at least ``min_digits``, that tell ``values`` apart.

    With that many digits :func:`~mrfoundry.core.units.format_significant` gives every
    two different values in ``values`` different texts. Equal values always read the same;
    they do not add digits, and neither do values that are not finite (``nan``, ``inf``).
    No more than 17 digits are added, which tell any two different finite doubles apart.
    For display only.
    """
    if min_digits < 1:
        raise ValueError(f"min_digits must be positive, got {min_digits}")
    # Rounding keeps the order, so it is enough to compare neighbors of the sorted values.
    ordered = sorted({value for value in values if math.isfinite(value)})
    digits = min_digits
    while digits < _MAX_DIGITS and any(
        format_significant(left, digits) == format_significant(right, digits)
        for left, right in pairwise(ordered)
    ):
        digits += 1
    return digits


def frame_interval_ms(frames_per_second: int) -> int:
    """Return the timer interval in milliseconds for ``frames_per_second`` (at least 1 ms)."""
    if frames_per_second <= 0:
        raise ValueError(f"frames_per_second must be positive, got {frames_per_second}")
    return max(1, round(_MS_PER_S / frames_per_second))


def shown_cells(grid: VoxelGrid) -> tuple[pv.UnstructuredGrid, NDArray[np.intp]]:
    """Return the voxels inside the solid as cells in meters, with their flat grid indices.

    The indices are positions in ``values.ravel(order="F")`` of an ``(nx, ny, nz)`` array,
    the cell order of VTK (x fastest), so one frame's values for the cells are
    ``values.ravel(order="F")[indices]``.
    """
    dimensions = [n + 1 for n in grid.mask.shape]
    image = pv.ImageData(dimensions=dimensions, spacing=grid.spacing_m, origin=grid.origin_m)
    indices = np.flatnonzero(grid.mask.ravel(order="F"))
    # pyvista's stubs name the builtin ``int`` as the dtype, which numpy arrays never have.
    cells = image.extract_cells(cast("Any", indices))
    return cells, indices


class _SteadyLabel(SelectableLabel):
    """A wrapped line that always has the height of :attr:`longest_text`.

    Its text changes with every frame. Without this, a text that needs one row more than the one
    before would move the controls below it while the frames are played.
    """

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWordWrap(True)
        self.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        self.longest_text = ""

    def heightForWidth(self, width: int) -> int:
        room = QRect(0, 0, width, _UNLIMITED_HEIGHT_PX)
        longest = self.fontMetrics().boundingRect(room, Qt.TextFlag.TextWordWrap, self.longest_text)
        return max(super().heightForWidth(width), longest.height())


class TimeSeriesView(QWidget):
    """Controls that play a :class:`TimeSeriesSource` in a plotter.

    ``plotter`` is the window's 3D view; without one (no usable OpenGL) only the controls
    work. ``still`` is for a series of one frame that is a picture of the whole run.
    Every user-visible string is set in :meth:`retranslate_ui`.

    For screen readers, the value of the slider is the frame number that the window shows, and
    its description is the line below it, which holds the time. While the frames are played, the
    slider has no such description, because it would change with every frame, and :meth:`play`
    takes the focus from the slider, whose value would be read out for every frame. A user who
    puts the focus back on the slider while it plays gets the frame numbers, and the time again
    after a pause. The line with the values of the shown frame changes with every frame too, so
    :meth:`play` takes the focus from it in the same way. A user who goes back to that line while it
    plays gets its new text for every frame.
    """

    frame_changed = Signal(int)
    """Another frame is shown: its index."""

    def __init__(
        self,
        source: TimeSeriesSource,
        plotter: QtInteractor | None = None,
        parent: QWidget | None = None,
        still: StillPicture | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("timeSeriesView")
        if still is not None and source.frame_count != 1:
            raise ValueError(f"a still picture has one frame, got {source.frame_count}")
        self._still = still
        self._source = source
        self._plotter = plotter
        self._actor: Any = None
        # The title the bar was added with, its key in the plotter's scalar bars. The title
        # it shows can differ: it is fitted to the view and follows the UI language.
        self._bar_title: str | None = None
        self._legend_label_actors: list[Any] = []
        self._cleared = False
        self._cells: pv.UnstructuredGrid | None = None
        self._cell_indices: NDArray[np.intp] | None = None
        # Found once, here, so that playing does not search the values of every frame.
        self._frame_ranges, self._gap_count = _frame_ranges_and_gaps(source)
        self._value_range = _whole_range(self._frame_ranges)
        self._time_digits = distinguishing_digits(
            [source.frame_time_s(index) for index in range(source.frame_count)], _TIME_DIGITS
        )
        self._range_digits = distinguishing_digits(self._value_range or (), _VALUE_DIGITS)
        self.decimal_point: Callable[[], str] = lambda: C_DECIMAL_POINT
        """Decimal separator of the UI language (set by the window); a dot by default."""

        layout = QVBoxLayout(self)
        self.slider = QSlider(Qt.Orientation.Horizontal, self)
        # The slider counts frames from 1, as the line below it does, so that a screen reader
        # announces the frame the window shows; :attr:`frame_index` stays 0-based.
        self.slider.setRange(_FIRST_FRAME_NUMBER, max(_FIRST_FRAME_NUMBER, source.frame_count))
        self.slider.setTracking(True)
        layout.addWidget(self.slider)
        self.time_label = QLabel(self)
        layout.addWidget(self.time_label)
        self.frame_values_label = _SteadyLabel(self)
        layout.addWidget(self.frame_values_label)

        buttons = QHBoxLayout()
        # Not checkable: its text says what it does next, and a check mark on "Pause" would
        # read as "paused".
        self.play_button = QPushButton(self)
        buttons.addWidget(self.play_button)
        self.speed_label = QLabel(self)
        buttons.addWidget(self.speed_label)
        self.speed_combo = QComboBox(self)
        # Wide enough for the texts of another language too.
        self.speed_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToContents)
        for frames_per_second in FRAMES_PER_SECOND_CHOICES:
            self.speed_combo.addItem("", frames_per_second)
        self.speed_combo.setCurrentIndex(FRAMES_PER_SECOND_CHOICES.index(DEFAULT_FRAMES_PER_SECOND))
        self.speed_label.setBuddy(self.speed_combo)
        buttons.addWidget(self.speed_combo)
        buttons.addStretch(1)
        layout.addLayout(buttons)

        self.range_label = SelectableLabel(self)
        self.range_label.setWordWrap(True)
        layout.addWidget(self.range_label)
        gap_row = QHBoxLayout()
        self.gap_sample = QLabel(self)
        gap_row.addWidget(self.gap_sample)
        self.gap_label = SelectableLabel(self)
        self.gap_label.setWordWrap(True)
        gap_row.addWidget(self.gap_label, 1)
        layout.addLayout(gap_row)
        if still is not None:
            sample = QPixmap(_GAP_SAMPLE_PX, _GAP_SAMPLE_PX)
            sample.fill(QColor(still.gap_color))
            self.gap_sample.setPixmap(sample)
        for part in (self.gap_sample, self.gap_label):
            part.setVisible(still is not None and self._gap_count > 0)

        self.timer = QTimer(self)
        self.timer.setInterval(frame_interval_ms(DEFAULT_FRAMES_PER_SECOND))
        self.timer.timeout.connect(self._advance)

        # Fires after the 3D view has handled its resize; several resize events in a row
        # cost one refit.
        self._refit_timer = QTimer(self)
        self._refit_timer.setSingleShot(True)
        self._refit_timer.setInterval(0)
        self._refit_timer.timeout.connect(self._refit_legend)
        if plotter is not None:
            plotter.installEventFilter(self)

        can_play = source.frame_count > 0 and still is None
        for widget in (self.slider, self.play_button, self.speed_combo):
            widget.setEnabled(can_play)

        self.slider.valueChanged.connect(self._on_slider_changed)
        self.play_button.clicked.connect(self._on_play_clicked)
        self.speed_combo.currentIndexChanged.connect(self._on_speed_changed)
        self.retranslate_ui()
        self._draw()

    # -- state -------------------------------------------------------------------------

    @property
    def source(self) -> TimeSeriesSource:
        """The played time series."""
        return self._source

    @property
    def frame_index(self) -> int:
        """Index of the shown frame (0 without frames)."""
        return self.slider.value() - _FIRST_FRAME_NUMBER

    @property
    def is_playing(self) -> bool:
        """Whether the frames are being played."""
        return self.timer.isActive()

    @property
    def frames_per_second(self) -> int:
        """The chosen playback speed."""
        return int(self.speed_combo.currentData())

    @property
    def value_range(self) -> tuple[float, float] | None:
        """The color range: the value range over all frames, or ``None`` without values."""
        return self._value_range

    @property
    def is_still(self) -> bool:
        """Whether this is one picture of the whole run, with nothing to play."""
        return self._still is not None

    @property
    def _colors_gaps(self) -> bool:
        """Whether voxels of the solid without a value are drawn in a color of their own."""
        return self._still is not None and self._gap_count > 0

    def set_frame(self, index: int) -> None:
        """Show frame ``index`` (clamped to the frames there are)."""
        self.slider.setValue(index + _FIRST_FRAME_NUMBER)

    def play(self) -> None:
        """Start playing from the shown frame; from the first one when at the last frame."""
        if self._source.frame_count < 2 or self._cleared:
            return
        if self.slider.hasFocus() or self.frame_values_label.hasFocus():
            self.play_button.setFocus()
        if self.frame_index >= self._source.frame_count - 1:
            self.set_frame(0)
        self.timer.start()
        self._update_play_state()

    def pause(self) -> None:
        """Stop playing; the shown frame stays."""
        self.timer.stop()
        self._update_play_state()

    def _update_play_state(self) -> None:
        self._update_play_text()
        self._update_slider_description()

    def _on_play_clicked(self) -> None:
        if self.is_playing:
            self.pause()
        else:
            self.play()

    def _advance(self) -> None:
        last = self._source.frame_count - 1
        if self.frame_index >= last:
            self.pause()
            return
        self.set_frame(self.frame_index + 1)
        if self.frame_index >= last:
            self.pause()

    def _on_speed_changed(self, _index: int) -> None:
        self.timer.setInterval(frame_interval_ms(self.frames_per_second))

    def _on_slider_changed(self, _value: int) -> None:
        self._update_time()
        self._draw()
        self.frame_changed.emit(self.frame_index)

    # -- 3D view -----------------------------------------------------------------------

    def _draw(self) -> None:
        """Show the current frame in the plotter (the first call adds the actor)."""
        if (
            self._plotter is None
            or self._cleared
            or self._source.frame_count == 0
            or (self._value_range is None and not self._colors_gaps)
        ):
            return
        values = np.asarray(self._source.frame_values(self.frame_index), dtype=np.float64)
        if self._cells is None or self._cell_indices is None:
            self._cells, self._cell_indices = shown_cells(self._source.grid)
            if self._cells.n_cells == 0:
                return
            self._cells.cell_data[SERIES_ARRAY] = values.ravel(order="F")[self._cell_indices]
            # Without any value there is only the color of the gaps, and no color bar to show.
            low, high = self._value_range or (0.0, 1.0)
            if self._value_range is not None:
                self._bar_title = self.legend_title()
            self._actor = self._plotter.add_mesh(
                self._cells,
                scalars=SERIES_ARRAY,
                cmap=_COLORMAP,
                # Fixed over all frames, so a color means the same value in every frame.
                clim=(low, high),
                show_scalar_bar=self._value_range is not None,
                # Only where it is needed: VTK draws a mesh with a transparent NaN color in its
                # pass for translucent meshes, where the far side shines through the near one.
                nan_opacity=0.0 if self._gap_count and not self._colors_gaps else 1.0,
                nan_color=None if self._still is None else self._still.gap_color,
                lighting=True,
                render=False,
                reset_camera=False,
                scalar_bar_args={
                    "title": self.legend_title(),
                    "n_labels": LEGEND_LABEL_COUNT,
                    "fmt": legend_label_format(low, high),
                    "vertical": False,
                    "position_x": LEGEND_POSITION[0],
                    "position_y": LEGEND_POSITION[1],
                    "width": LEGEND_SIZE[0],
                    "height": LEGEND_SIZE[1],
                },
            )
            if self._bar_title is not None:
                self._add_legend_background()
            self._fit_legend()
        elif self._cells.n_cells:
            np.copyto(
                self._cells.cell_data[SERIES_ARRAY], values.ravel(order="F")[self._cell_indices]
            )
            self._cells.Modified()
        self._plotter.render()

    def _add_legend_background(self) -> None:
        """Put the background color of the 3D view behind the title and the labels of the bar.

        :func:`legend_tick_actors` copies the text properties of the bar to the labels it makes.
        """
        assert self._plotter is not None
        bar = self._plotter.scalar_bars[self._bar_title]
        for text in (bar.GetTitleTextProperty(), bar.GetLabelTextProperty()):
            text.SetBackgroundColor(pv.global_theme.background.float_rgb)
            text.SetBackgroundOpacity(_LEGEND_TEXT_BACKGROUND_OPACITY)

    def _remove_legend_labels(self) -> None:
        if self._plotter is not None:
            for label in self._legend_label_actors:
                self._plotter.renderer.remove_actor(label, render=False)
        self._legend_label_actors = []

    def _measurable_view(self) -> bool:
        """Whether texts can be measured in the 3D view; gives its window the current size.

        The render window only learns the size of the widget at its first render or resize.
        A view that is not shown has no size yet; its legend is fitted when it is shown.
        """
        plotter = self._plotter
        if plotter is None or not plotter.isVisible():
            return False
        render_window = plotter.render_window
        if render_window is None:
            return False
        ratio = plotter.devicePixelRatioF()
        size = (round(plotter.width() * ratio), round(plotter.height() * ratio))
        if tuple(render_window.GetSize()) != size:
            render_window.SetSize(*size)
        return True

    def _legend_bottom(self, bar: Any, texts: Sequence[str]) -> float | None:
        """Lower edge of the color bar, as a fraction of the view, with room for ``texts`` below.

        It is that of ``LEGEND_POSITION``, or higher in a low view, because the labels hang a fixed
        number of pixels below the bar. ``None`` when the view is too low for labels.
        """
        assert self._plotter is not None
        renderer = self._plotter.renderer
        text_height_px = 0.0
        for label in legend_tick_actors(bar, texts, LEGEND_POSITION, LEGEND_SIZE):
            box = [0.0] * 4
            label.GetBoundingBox(renderer, box)
            text_height_px = max(text_height_px, -box[2])  # the text hangs below its position
        needed_px = LEGEND_LABEL_GAP_PX + text_height_px + _LABEL_MARGIN_PX
        bottom = max(LEGEND_POSITION[1], needed_px / max(1, renderer.GetSize()[1]))
        return bottom if bottom + LEGEND_SIZE[1] <= _HIGHEST_LEGEND_TOP else None

    def _fit_legend(self) -> None:
        """Fit the color bar's title to the view and label its ticks in the UI language.

        VTK prints its own labels with a dot, so they are replaced by text actors, as the
        main window does for the distance field (:mod:`mrfoundry.app.legend_labels`). In a
        narrow view the title is wrapped or shortened, but keeps its unit, and fewer ticks
        or none are labeled. In a low view the bar moves up, so that the labels below it are whole;
        a view too low for that has no labels. A view that is not shown gets the whole title, all
        labels and the bar at ``LEGEND_POSITION``.
        """
        self._remove_legend_labels()
        if self._plotter is None or self._bar_title is None or self._value_range is None:
            return
        if self._bar_title not in self._plotter.scalar_bars:
            return
        bar = self._plotter.scalar_bars[self._bar_title]
        renderer = self._plotter.renderer
        low, high = self._value_range
        number_format = legend_label_format(low, high)
        title = self.legend_title()
        position = LEGEND_POSITION
        texts = legend_tick_texts(
            low, high, LEGEND_LABEL_COUNT, number_format, self.decimal_point()
        )
        if self._measurable_view():
            bottom = self._legend_bottom(bar, texts)
            if bottom is not None:
                position = (LEGEND_POSITION[0], bottom)
            title = legend_title_fitted(bar, title, position, LEGEND_SIZE, renderer)
            labels = []
            if bottom is not None:
                labels = legend_tick_actors_fitted(
                    bar,
                    low,
                    high,
                    number_format,
                    self.decimal_point(),
                    position,
                    LEGEND_SIZE,
                    renderer,
                )
        else:
            labels = legend_tick_actors(bar, texts, position, LEGEND_SIZE)
        bar.SetPosition(*position)
        bar.SetTitle(title)
        for label in labels:
            renderer.add_actor(label, reset_camera=False, pickable=False, render=False)
            self._legend_label_actors.append(label)

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        """Fit the color bar again once the 3D view has been resized or shown."""
        # Not the labels: a very narrow view has none, and must get them back when widened.
        if (
            event.type() in (QEvent.Type.Resize, QEvent.Type.Show)
            and watched is self._plotter
            and self._actor is not None
        ):
            self._refit_timer.start()
        return super().eventFilter(watched, event)

    def _refit_legend(self) -> None:
        if self._plotter is None or self._actor is None:
            return
        self._fit_legend()
        self._plotter.render()

    def shown_legend_labels(self) -> list[str]:
        """The tick labels drawn under the color bar.

        The list is empty without a color bar, and when the view is too narrow for two labels
        or too low for one.
        """
        return [str(label.GetInput()) for label in self._legend_label_actors]

    def shown_values(self) -> NDArray[np.float64] | None:
        """The values drawn for the voxels inside the solid, or ``None`` when none are drawn."""
        if self._cells is None or self._cells.n_cells == 0:
            return None
        return np.array(self._cells.cell_data[SERIES_ARRAY], dtype=np.float64)

    def clear(self) -> None:
        """Stop playing, remove the actor and the color bar, and disable the controls.

        The view is finished afterwards: a new time series needs a new view.
        """
        self.pause()
        self._cleared = True
        for widget in (self.slider, self.play_button, self.speed_combo):
            widget.setEnabled(False)
        self._refit_timer.stop()
        if self._plotter is not None:
            # PySide6 raises RuntimeError when the window has deleted the 3D view already.
            with contextlib.suppress(RuntimeError):
                self._plotter.removeEventFilter(self)
        self._remove_legend_labels()
        if self._plotter is not None and self._actor is not None:
            self._plotter.remove_actor(self._actor, render=False)
            if self._bar_title is not None and self._bar_title in self._plotter.scalar_bars:
                self._plotter.scalar_bars.remove_scalar_bar(self._bar_title, render=False)
            self._plotter.render()
        self._actor = None
        self._bar_title = None
        self._cells = None
        self._cell_indices = None

    # -- texts -------------------------------------------------------------------------

    def number(self, value: float, digits: int = _VALUE_DIGITS) -> str:
        """Return ``value`` with ``digits`` significant digits and the UI's decimal separator."""
        return localize_number(format_significant(value, digits), self.decimal_point())

    def legend_title(self) -> str:
        """Whole title of the color bar, the quantity and its unit, before it is fitted."""
        return self.tr("{quantity} [{unit}]").format(
            quantity=self._source.quantity, unit=self._source.unit
        )

    def changeEvent(self, event: QEvent) -> None:
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()
        super().changeEvent(event)

    def retranslate_ui(self) -> None:
        """Set every user-visible string in the current language."""
        self.slider.setToolTip(self.tr("Move through the frames of the time series"))
        self.slider.setAccessibleName(self.tr("Frame"))
        self.speed_label.setText(self.tr("&Speed:"))
        self.speed_combo.setToolTip(self.tr("Frames shown per second of playback"))
        for item, frames_per_second in enumerate(FRAMES_PER_SECOND_CHOICES):
            self.speed_combo.setItemText(
                item, self.tr("{count} frames/s").format(count=frames_per_second)
            )
        self._update_play_text()
        self.frame_values_label.longest_text = max(
            (self._frame_values_text(index) for index in range(self._source.frame_count)),
            key=len,
            default="",
        )
        self._update_time()
        self.range_label.setText(self.range_text())
        if self._still is not None:
            self.gap_label.setText(self._still.gap_meaning())
            for widget in (self.slider, self.play_button, self.speed_combo):
                widget.setToolTip(self._still.reason())
        if self._actor is not None and self._plotter is not None:
            self._fit_legend()
            self._plotter.render()

    def _update_play_text(self) -> None:
        if self.is_playing:
            self.play_button.setText(self.tr("&Pause"))
            self.play_button.setToolTip(self.tr("Stop playing at the shown frame"))
        else:
            self.play_button.setText(self.tr("&Play"))
            self.play_button.setToolTip(self.tr("Play the frames up to the last one"))

    def _update_time(self) -> None:
        self.time_label.setText(self.time_text())
        self.frame_values_label.setText(self.frame_values_text())
        self._update_slider_description()

    def _update_slider_description(self) -> None:
        # Without a description, Qt gives screen readers the tool tip.
        self.slider.setAccessibleDescription("" if self.is_playing else self.time_text())

    def time_text(self) -> str:
        """Return the text that describes the shown frame."""
        count = self._source.frame_count
        if count == 0:
            return self.tr("No frames to play.")
        if self._still is not None:
            return self._still.reason()
        return self.tr("Frame {index} of {count}, t = {time} s").format(
            index=self.frame_index + _FIRST_FRAME_NUMBER,
            count=count,
            time=self.number(self._source.frame_time_s(self.frame_index), self._time_digits),
        )

    def frame_values_text(self) -> str:
        """Return the text that gives the lowest and highest value of the shown frame.

        They are those of the drawn voxels, the ones inside the solid. Voxels without a value do
        not count. The digits are those of :meth:`range_text`, so two close values can read the
        same: more digits would show the rounding errors of metal that has one temperature. Empty
        without frames.
        """
        return self._frame_values_text(self.frame_index) if self._frame_ranges else ""

    def _frame_values_text(self, index: int) -> str:
        ends = self._frame_ranges[index]
        if self._still is not None:
            return self._still_values_text(self._still, ends)
        if ends is None:
            return self.tr("Metal voxels in this frame: no values.")
        low, high = (self.number(value, self._range_digits) for value in ends)
        return self.tr(
            "Metal voxels in this frame: lowest {low} {unit}, highest {high} {unit}"
        ).format(low=low, high=high, unit=self._source.unit)

    def _still_values_text(self, still: StillPicture, ends: tuple[float, float] | None) -> str:
        if ends is None:
            text = self.tr("Metal voxels: no values.")
        else:
            low, high = (self.number(value, self._range_digits) for value in ends)
            text = self.tr("Metal voxels: lowest {low} {unit}, highest {high} {unit}.").format(
                low=low, high=high, unit=self._source.unit
            )
        if self._gap_count:
            total = int(np.count_nonzero(self._source.grid.mask))
            text = f"{text} {still.gap_count(self._gap_count, total)}"
        return text

    def range_text(self) -> str:
        """Return the text that gives the color range over all frames.

        Both ends get the same digits, enough that different ends never read the same.
        """
        if self._value_range is None:
            return self.tr("No values to show.")
        low, high = self._value_range
        text = (
            self.tr("Color range over all frames: {low}{dash}{high} {unit}")
            if self._still is None
            else self.tr("Color range: {low}{dash}{high} {unit}")
        )
        return text.format(
            low=self.number(low, self._range_digits),
            dash=_EN_DASH,
            high=self.number(high, self._range_digits),
            unit=self._source.unit,
        )
