"""The temperature curves of the thermocouples of a results file, as a plot and as a table.

:class:`ThermocoupleCurvesPage` plots temperature over time with a marker at the time that the
player shows, beside a list that names the curves. :class:`ThermocoupleTable` lists every recorded
value, for reading without the plot. Both are parts of
:class:`~mrfoundry.app.solidification_results_window.SolidificationResultsWindow`.

**Only recorded values are shown.** The curves are in SI
(:class:`~mrfoundry.app.solidification_series.ThermocoupleCurve`); K becomes °C for display and
nothing else is calculated. The curve of a long run has many more points than the plot has pixels.
Then only some of them are drawn (:func:`drawn_points`): of the points in one column of pixels the
first, the last, the lowest and the highest. No drawn point is a mean, and no peak is lost.

**Time of the marker.** A frame can lie between two steps of the run, where no curve has a value.
The marker is at the time of the frame, and the values beside it are those of the last step that is
not after it, with the time of that step (:func:`recorded_index`).

**Telling curves apart.** Each curve has a number, which stands on the curve, in the list and in the
table. Color and dash pattern differ from one curve to the next as well.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Sequence
from typing import Any, Final

import numpy as np
from numpy.typing import NDArray
from PySide6.QtCore import (
    QAbstractTableModel,
    QEvent,
    QModelIndex,
    QPersistentModelIndex,
    QPointF,
    QRectF,
    QSize,
    Qt,
)
from PySide6.QtGui import (
    QColor,
    QIcon,
    QPainter,
    QPaintEvent,
    QPalette,
    QPen,
    QPixmap,
    QPolygonF,
    QResizeEvent,
)
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QSizePolicy,
    QTableView,
    QVBoxLayout,
    QWidget,
)

from mrfoundry.app.number_text import C_DECIMAL_POINT, localize_number
from mrfoundry.app.side_panel import plain_tool_tip
from mrfoundry.app.solidification_series import ThermocoupleCurve
from mrfoundry.app.time_series_view import distinguishing_digits
from mrfoundry.core.units import CELSIUS_ZERO_K, format_significant

__all__ = [
    "ThermocoupleCurvesPage",
    "ThermocouplePlot",
    "ThermocoupleTable",
    "axis_ticks",
    "drawn_points",
    "recorded_index",
]

_PLOT_MIN_SIZE_PX: Final = (240, 140)
"""Least size of the plot; the height is that of the 3D view, whose place it takes."""
_LIST_WIDTH_PX: Final = (150, 260)
"""Least and greatest width of the list of curves."""
_TABLE_MIN_HEIGHT_PX: Final = 140
_COLUMN_WIDTH_PX: Final = (90, 240)
"""Least and greatest width that a column of the table gets for its title."""
_GAP_PX: Final = 4
_LINE_WIDTH_PX: Final = 2.0
_MARKER_WIDTH_PX: Final = 1.5
_SAMPLE_SIZE_PX: Final = (36, 14)
"""Size of the piece of line in the list of curves."""
_TICK_ROOM: Final = 1.5
"""Least room for one tick of the temperature axis, in heights of its label."""
_TIME_TICK_ROOM: Final = 2.5
"""Least room for one tick of the time axis, in widths of its label."""
_MOST_TICKS: Final = 12
"""Most ticks of an axis, however large the plot is."""
_LEAST_SPAN_C: Final = 1.0
"""Least range of the temperature axis, so that rounding errors do not look like a curve."""
_MARGIN_SHARE: Final = 0.04
"""Free share of the temperature range above and below the curves."""
_TIME_ROUNDING: Final = 1e-9
"""Relative difference of two times that is only rounding. The solver multiplies the length of a
step by its number, so a step that ends at an output time can have a slightly larger time."""
_WIDTH_SAMPLES: Final = 100
"""Rows whose times are measured for the width of the time column."""
_TIME_DIGITS: Final = 6
"""Fewest significant digits of a time, as in the player."""
_TICK_DIGITS: Final = 4
_GRID_ALPHA: Final = 40

_LIGHT_COLORS: Final = (
    *("#257de0", "#f47230", "#00b894", "#f2a600"),
    *("#ee7fac", "#008a17", "#6a4ce2", "#ec4647"),
)
_DARK_COLORS: Final = (
    *("#338ced", "#e76624", "#00a888", "#d28e05"),
    *("#e24d8b", "#0aac23", "#9887ef", "#eb6263"),
)
"""Colors on a light and on a dark background, in an order in which neighbors differ also for people
with a color vision deficiency."""
_DASHES: Final[tuple[tuple[float, ...], ...]] = (
    (),
    (5.0, 3.0),
    (1.5, 2.0),
    (8.0, 3.0, 1.5, 3.0),
    (12.0, 4.0),
)
"""Dash patterns in line widths; the first is a solid line. Their number has no common divisor with
that of the colors, so 40 curves have different lines."""


def drawn_points(
    times_s: NDArray[np.float64], values: NDArray[np.float64], columns: int
) -> NDArray[np.intp]:
    """The indices of the points to draw in a plot that is ``columns`` pixels wide.

    All of them when there are few. Otherwise the first, the last, the lowest and the highest one
    in every column, which cover the same pixels as all of them.
    """
    count = len(times_s)
    columns = max(1, columns)
    if count <= 4 * columns:
        return np.arange(count)
    ends = np.searchsorted(times_s, np.linspace(times_s[0], times_s[-1], columns + 1)[1:-1])
    borders = np.unique(np.concatenate(([0], ends, [count])))
    chosen: list[int] = []
    for start, stop in zip(borders[:-1].tolist(), borders[1:].tolist(), strict=True):
        part = values[start:stop]
        chosen += (start, start + int(part.argmin()), start + int(part.argmax()), stop - 1)
    return np.unique(np.array(chosen, dtype=np.intp))


def recorded_index(times_s: NDArray[np.float64], time_s: float) -> int:
    """The index of the last recorded time that is not after ``time_s``; 0 before the first.

    A time that differs from ``time_s`` only by rounding is not after it.
    """
    latest_s = time_s + _TIME_ROUNDING * abs(time_s)
    return max(0, int(np.searchsorted(times_s, latest_s, side="right")) - 1)


def axis_ticks(low: float, high: float, most: int) -> list[float]:
    """Round values from ``low`` to ``high`` for the labels of an axis.

    They are multiples of 1, 2 or 5 times a power of ten, about ``most`` of them and never more
    than ``most`` + 1. A small ``most`` or a narrow range can give one or none.
    """
    if not high > low:
        return [low]
    rough = (high - low) / max(1, most - 1)
    power = 10.0 ** math.floor(math.log10(rough))
    step = next(
        (factor * power for factor in (1.0, 2.0, 5.0) if factor * power >= rough), 10.0 * power
    )
    first, last = math.ceil(low / step), math.floor(high / step)
    return [number * step for number in range(first, last + 1)]


def _celsius_text(kelvin: float, decimal_point: str) -> str:
    """A temperature in °C with one decimal; ``z`` keeps a rounded zero from reading "-0.0"."""
    return localize_number(f"{kelvin - CELSIUS_ZERO_K:z.1f}", decimal_point)


def _time_text(times_s: NDArray[np.float64], index: int, decimal_point: str) -> str:
    """A recorded time with enough digits to differ from the ones before and after it."""
    near = times_s[max(0, index - 1) : index + 2].tolist()
    digits = distinguishing_digits(near, _TIME_DIGITS)
    return localize_number(format_significant(float(times_s[index]), digits), decimal_point)


def _curve_pen(index: int, palette: QPalette) -> QPen:
    """The line of curve ``index`` on the background of ``palette``."""
    dark = palette.color(QPalette.ColorRole.Base).lightnessF() < 0.5
    colors = _DARK_COLORS if dark else _LIGHT_COLORS
    pen = QPen(QColor(colors[index % len(colors)]), _LINE_WIDTH_PX)
    pen.setCapStyle(Qt.PenCapStyle.FlatCap)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    dashes = _DASHES[index % len(_DASHES)]
    if dashes:
        pen.setDashPattern(dashes)
    return pen


class ThermocouplePlot(QWidget):
    """Temperature in °C over time in s, one line for each curve, and the marker.

    The curves are drawn into a pixmap, once for each size, so moving the marker costs the same
    for a short and a long run.
    """

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("thermocouplePlot")
        self.setMinimumSize(*_PLOT_MIN_SIZE_PX)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.decimal_point: Callable[[], str] = lambda: C_DECIMAL_POINT
        self._curves: tuple[ThermocoupleCurve, ...] = ()
        self._range_c = (0.0, 1.0)
        self._ends_c = (0.0, 1.0)
        self._marker_s: float | None = None
        self._pixmap: QPixmap | None = None
        self.retranslate_ui()

    def set_curves(self, curves: Sequence[ThermocoupleCurve]) -> None:
        """Show ``curves``, which have the same times, without a marker."""
        self._curves = tuple(curves)
        self._marker_s = None
        if curves:
            low = min(float(curve.temperature_k.min()) for curve in curves) - CELSIUS_ZERO_K
            high = max(float(curve.temperature_k.max()) for curve in curves) - CELSIUS_ZERO_K
            missing = max(0.0, _LEAST_SPAN_C - (high - low)) / 2.0
            margin = _MARGIN_SHARE * (high - low) + missing
            self._range_c = (low - margin, high + margin)
            self._ends_c = (low, high)
        self.redraw()

    def set_marker(self, time_s: float) -> None:
        """Move the marker to ``time_s``."""
        self._marker_s = time_s
        self.update()

    @property
    def marker_time_s(self) -> float | None:
        """The time of the marker."""
        return self._marker_s

    def redraw(self) -> None:
        """Draw the curves again at the next paint event."""
        self._pixmap = None
        self.update()

    # -- geometry ----------------------------------------------------------------------

    def _temperature_ticks(self) -> list[float]:
        line = self.fontMetrics().height()
        height = self.height() - 3 * line - 3 * _GAP_PX
        for most in range(_MOST_TICKS, 1, -1):
            ticks = axis_ticks(*self._range_c, most)
            if len(ticks) >= 2 and len(ticks) * _TICK_ROOM * line <= height:
                return ticks
        # Too low for two round values: the lowest and the highest recorded one.
        return sorted(set(self._ends_c))

    def _time_ticks(self, width: float) -> list[float]:
        metrics = self.fontMetrics()
        for most in range(_MOST_TICKS, 1, -1):
            ticks = axis_ticks(*self._time_range(), most)
            widest = max(map(metrics.horizontalAdvance, self._tick_texts(ticks)), default=0)
            if len(ticks) >= 2 and len(ticks) * _TIME_TICK_ROOM * widest <= width:
                return ticks
        return list(self._time_range())

    def _tick_texts(self, ticks: Sequence[float]) -> list[str]:
        digits = distinguishing_digits(ticks, _TICK_DIGITS)
        point = self.decimal_point()
        return [localize_number(format_significant(tick, digits), point) for tick in ticks]

    def plot_area(self) -> QRectF:
        """The rectangle of the curves: below the title of one axis, above that of the other."""
        metrics = self.fontMetrics()
        line = metrics.height()
        texts = self._tick_texts(self._temperature_ticks())
        left = max((metrics.horizontalAdvance(text) for text in texts), default=0) + 3 * _GAP_PX
        top = line + _GAP_PX
        right, bottom = self.width() - 3 * _GAP_PX, self.height() - 2 * line - 2 * _GAP_PX
        return QRectF(left, top, max(1, right - left), max(1, bottom - top))

    def position(self, time_s: float, temperature_k: float) -> QPointF:
        """Where a point of a curve is drawn."""
        area = self.plot_area()
        start_s, end_s = self._time_range()
        low, high = self._range_c
        return QPointF(
            area.left() + (time_s - start_s) / (end_s - start_s) * area.width(),
            area.bottom() - (temperature_k - CELSIUS_ZERO_K - low) / (high - low) * area.height(),
        )

    def _time_range(self) -> tuple[float, float]:
        times = self._curves[0].times_s
        start, end = float(times[0]), float(times[-1])
        return (start, end) if end > start else (start, start + 1.0)

    # -- drawing -----------------------------------------------------------------------

    def paintEvent(self, _event: QPaintEvent) -> None:
        if not self._curves:
            return
        ratio = self.devicePixelRatioF()
        if self._pixmap is None or self._pixmap.devicePixelRatio() != ratio:
            self._pixmap = self._drawn_curves(ratio)
        painter = QPainter(self)
        painter.drawPixmap(0, 0, self._pixmap)
        if self._marker_s is not None:
            area = self.plot_area()
            x = self.position(self._marker_s, CELSIUS_ZERO_K).x()
            color = self.palette().color(QPalette.ColorRole.Text)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setPen(QPen(color, _MARKER_WIDTH_PX))
            painter.drawLine(QPointF(x, area.top()), QPointF(x, area.bottom()))
            painter.setBrush(color)
            half = float(_GAP_PX)
            painter.drawPolygon(
                QPolygonF(
                    [
                        QPointF(x - half, area.top() - half),
                        QPointF(x + half, area.top() - half),
                        QPointF(x, area.top() + half),
                    ]
                )
            )
        painter.end()

    def _drawn_curves(self, ratio: float) -> QPixmap:
        """The plot without the marker."""
        palette = self.palette()
        pixmap = QPixmap(QSize(round(self.width() * ratio), round(self.height() * ratio)))
        pixmap.setDevicePixelRatio(ratio)
        pixmap.fill(palette.color(QPalette.ColorRole.Base))
        painter = QPainter(pixmap)
        painter.setFont(self.font())
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        area = self.plot_area()
        self._draw_axes(painter, area)

        start_s, end_s = self._time_range()
        low, high = self._range_c
        painter.save()
        painter.setClipRect(area)
        for number, curve in enumerate(self._curves):
            points = drawn_points(curve.times_s, curve.temperature_k, round(area.width() * ratio))
            x = area.left() + (curve.times_s[points] - start_s) / (end_s - start_s) * area.width()
            shown = curve.temperature_k[points] - CELSIUS_ZERO_K
            y = area.bottom() - (shown - low) / (high - low) * area.height()
            painter.setPen(_curve_pen(number, palette))
            painter.drawPolyline(
                QPolygonF([QPointF(*point) for point in zip(x.tolist(), y.tolist(), strict=True)])
            )
        painter.restore()
        self._draw_numbers(painter, area)
        painter.end()
        return pixmap

    def _draw_axes(self, painter: QPainter, area: QRectF) -> None:
        metrics = self.fontMetrics()
        line = metrics.height()
        text_color = self.palette().color(QPalette.ColorRole.Text)
        grid_color = QColor(text_color)
        grid_color.setAlpha(_GRID_ALPHA)
        start_s, _end_s = self._time_range()

        ticks = self._temperature_ticks()
        for tick, text in zip(ticks, self._tick_texts(ticks), strict=True):
            y = self.position(start_s, tick + CELSIUS_ZERO_K).y()
            painter.setPen(QPen(grid_color, 1.0))
            painter.drawLine(QPointF(area.left(), y), QPointF(area.right(), y))
            painter.setPen(text_color)
            room = QRectF(0.0, y - line / 2, area.left() - _GAP_PX, line)
            painter.drawText(
                room, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, text
            )

        ticks = self._time_ticks(area.width())
        for tick, text in zip(ticks, self._tick_texts(ticks), strict=True):
            x = self.position(tick, CELSIUS_ZERO_K).x()
            painter.setPen(QPen(grid_color, 1.0))
            painter.drawLine(QPointF(x, area.top()), QPointF(x, area.bottom()))
            painter.setPen(text_color)
            width = metrics.horizontalAdvance(text) + 1.0
            left = min(x - width / 2, self.width() - width)
            room = QRectF(left, area.bottom() + _GAP_PX, width, line)
            painter.drawText(room, Qt.AlignmentFlag.AlignCenter, text)

        painter.setPen(QPen(text_color, 1.0))
        painter.drawLine(area.bottomLeft(), area.bottomRight())
        painter.drawLine(area.topLeft(), area.bottomLeft())
        painter.drawText(
            QRectF(_GAP_PX, 0.0, self.width(), line),
            Qt.AlignmentFlag.AlignLeft,
            self.temperature_title(),
        )
        painter.drawText(
            QRectF(0.0, area.bottom() + _GAP_PX + line, area.right(), line),
            Qt.AlignmentFlag.AlignRight,
            self.time_title(),
        )

    def _draw_numbers(self, painter: QPainter, area: QRectF) -> None:
        """The number of each curve on a recorded point of it, each at another time."""
        metrics = self.fontMetrics()
        start_s, end_s = self._time_range()
        palette = self.palette()
        for number, curve in enumerate(self._curves):
            share = (number + 0.5) / len(self._curves)
            index = recorded_index(curve.times_s, start_s + share * (end_s - start_s))
            center = self.position(float(curve.times_s[index]), float(curve.temperature_k[index]))
            text = str(number + 1)
            height = metrics.height()
            width = max(height, metrics.horizontalAdvance(text) + 2 * _GAP_PX)
            box = QRectF(0.0, 0.0, width, height)
            box.moveCenter(center)
            box.moveLeft(min(max(box.left(), area.left()), area.right() - width))
            box.moveTop(min(max(box.top(), area.top()), area.bottom() - height))
            painter.setPen(QPen(_curve_pen(number, palette).color(), 1.0))
            painter.setBrush(palette.color(QPalette.ColorRole.Base))
            painter.drawRoundedRect(box, height / 2, height / 2)
            painter.setPen(palette.color(QPalette.ColorRole.Text))
            painter.drawText(box, Qt.AlignmentFlag.AlignCenter, text)

    # -- texts and events --------------------------------------------------------------

    def temperature_title(self) -> str:
        """Title of the temperature axis."""
        return self.tr("Temperature [°C]")

    def time_title(self) -> str:
        """Title of the time axis."""
        return self.tr("Time [s]")

    def retranslate_ui(self) -> None:
        """Set every text in the current language."""
        self.setAccessibleName(self.tr("Temperature curves of the thermocouples"))
        self.setAccessibleDescription(self.tr('The tab "Curve values" lists the same values.'))
        self.redraw()

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self.redraw()

    def changeEvent(self, event: QEvent) -> None:
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()
        elif event.type() in (QEvent.Type.PaletteChange, QEvent.Type.FontChange):
            self.redraw()
        super().changeEvent(event)


class ThermocoupleCurvesPage(QWidget):
    """The plot, and beside it the list of the curves with their values at the marker."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._curves: tuple[ThermocoupleCurve, ...] = ()
        self._decimal_point: Callable[[], str] = lambda: C_DECIMAL_POINT
        self._index = 0
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.plot = ThermocouplePlot(self)
        layout.addWidget(self.plot, 3)
        side = QVBoxLayout()
        self.time_label = QLabel(self)
        self.time_label.setTextFormat(Qt.TextFormat.PlainText)
        self.time_label.setWordWrap(True)
        self.time_label.setFixedWidth(_LIST_WIDTH_PX[0])
        side.addWidget(self.time_label)
        self.curve_list = QListWidget(self)
        self.curve_list.setMinimumWidth(_LIST_WIDTH_PX[0])
        self.curve_list.setMaximumWidth(_LIST_WIDTH_PX[1])
        self.curve_list.setMinimumHeight(0)
        self.curve_list.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Ignored)
        self.curve_list.setIconSize(QSize(*_SAMPLE_SIZE_PX))
        # A long name scrolls, so the keyboard reaches all of it.
        self.curve_list.setTextElideMode(Qt.TextElideMode.ElideNone)
        self.time_label.setBuddy(self.curve_list)
        side.addWidget(self.curve_list, 1)
        layout.addLayout(side, 1)
        self.retranslate_ui()

    def set_decimal_point(self, decimal_point: Callable[[], str]) -> None:
        """Set what gives the decimal separator of the UI language."""
        self._decimal_point = self.plot.decimal_point = decimal_point

    def set_curves(self, curves: Sequence[ThermocoupleCurve]) -> None:
        """Show ``curves``, which have the same times."""
        self._curves = tuple(curves)
        self._index = 0
        self.plot.set_curves(curves)
        self.curve_list.clear()
        for curve in curves:
            item = QListWidgetItem(self.curve_list)
            item.setToolTip(plain_tool_tip(curve.name))
        self._update_samples()
        self._update_values()

    def set_time(self, time_s: float) -> None:
        """Move the marker to ``time_s`` and show the values of that time."""
        if not self._curves:
            return
        self._index = recorded_index(self._curves[0].times_s, time_s)
        self.plot.set_marker(time_s)
        self._update_values()

    def _update_samples(self) -> None:
        """The piece of line of each curve in the list."""
        ratio = self.devicePixelRatioF()
        width, height = _SAMPLE_SIZE_PX
        for number in range(len(self._curves)):
            pixmap = QPixmap(QSize(round(width * ratio), round(height * ratio)))
            pixmap.setDevicePixelRatio(ratio)
            pixmap.fill(self.palette().color(QPalette.ColorRole.Base))
            painter = QPainter(pixmap)
            painter.setPen(_curve_pen(number, self.palette()))
            painter.drawLine(QPointF(0.0, height / 2), QPointF(width, height / 2))
            painter.end()
            self.curve_list.item(number).setIcon(QIcon(pixmap))

    def _update_values(self) -> None:
        if not self._curves:
            self.time_label.setText("")
            return
        point = self._decimal_point()
        self.time_label.setText(
            self.tr("Values recorded at {time} s:").format(
                time=_time_text(self._curves[0].times_s, self._index, point)
            )
        )
        for number, curve in enumerate(self._curves):
            text = self.tr("{number}: {value} °C, {name}")
            if not curve.interpolated:
                text = self.tr("{number}: {value} °C (voxel), {name}")
            value = _celsius_text(float(curve.temperature_k[self._index]), point)
            self.curve_list.item(number).setText(
                text.format(number=number + 1, value=value, name=" ".join(curve.name.split()))
            )

    def retranslate_ui(self) -> None:
        """Set every text in the current language; the plot sets its own."""
        self.curve_list.setAccessibleName(self.tr("Thermocouples and their values"))
        self._update_values()

    def changeEvent(self, event: QEvent) -> None:
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()
        elif event.type() == QEvent.Type.PaletteChange and hasattr(self, "curve_list"):
            self._update_samples()
        super().changeEvent(event)


class _CurveModel(QAbstractTableModel):
    """One row for each recorded time and one column for each curve, made when they are shown."""

    def __init__(self, table: ThermocoupleTable) -> None:
        super().__init__(table)
        self._table = table
        self.curves: tuple[ThermocoupleCurve, ...] = ()
        self.marked_row = 0

    def rowCount(self, parent: QModelIndex | QPersistentModelIndex | None = None) -> int:
        inside = parent is not None and parent.isValid()
        return 0 if inside or not self.curves else len(self.curves[0].times_s)

    def columnCount(self, parent: QModelIndex | QPersistentModelIndex | None = None) -> int:
        inside = parent is not None and parent.isValid()
        return 0 if inside or not self.curves else len(self.curves) + 1

    def data(
        self,
        index: QModelIndex | QPersistentModelIndex,
        role: int = Qt.ItemDataRole.DisplayRole,
    ) -> Any:
        if not index.isValid():
            return None
        if role == Qt.ItemDataRole.TextAlignmentRole:
            return Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        if role != Qt.ItemDataRole.DisplayRole:
            return None
        point = self._table.decimal_point()
        if index.column() == 0:
            return _time_text(self.curves[0].times_s, index.row(), point)
        curve = self.curves[index.column() - 1]
        return _celsius_text(float(curve.temperature_k[index.row()]), point)

    def headerData(
        self,
        section: int,
        orientation: Qt.Orientation,
        role: int = Qt.ItemDataRole.DisplayRole,
    ) -> Any:
        if orientation == Qt.Orientation.Vertical:
            if role == Qt.ItemDataRole.DisplayRole:
                return "\N{BLACK RIGHT-POINTING POINTER}" if section == self.marked_row else " "
            return None
        if role == Qt.ItemDataRole.DisplayRole:
            return self._table.column_title(section)
        if role == Qt.ItemDataRole.ToolTipRole:
            return plain_tool_tip(self._table.column_title(section))
        return None

    def set_curves(self, curves: Sequence[ThermocoupleCurve]) -> None:
        self.beginResetModel()
        self.curves = tuple(curves)
        self.marked_row = 0
        self.endResetModel()

    def mark(self, row: int) -> None:
        before, self.marked_row = self.marked_row, row
        for changed in (before, row):
            self.headerDataChanged.emit(Qt.Orientation.Vertical, changed, changed)


class ThermocoupleTable(QTableView):
    """Every recorded value of every curve; a pointer marks the row of the shown time."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("thermocoupleTable")
        self.decimal_point: Callable[[], str] = lambda: C_DECIMAL_POINT
        self._model = _CurveModel(self)
        self.setModel(self._model)
        self.setMinimumHeight(_TABLE_MIN_HEIGHT_PX)
        self.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        # Tab leaves the table; the arrow keys move in it.
        self.setTabKeyNavigation(False)
        # All rows have one height, so a long run does not have to be measured.
        self.verticalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Fixed)
        # The number and the mark come first, so they stay when a long name is cut.
        self.horizontalHeader().setDefaultAlignment(
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
        )
        self.horizontalHeader().setTextElideMode(Qt.TextElideMode.ElideRight)
        self.retranslate_ui()

    def set_curves(self, curves: Sequence[ThermocoupleCurve]) -> None:
        """Show ``curves``, which have the same times."""
        self._model.set_curves(curves)
        self._fit_columns()

    def set_time(self, time_s: float) -> None:
        """Mark the last row that is not after ``time_s``.

        The table goes there too, unless it has the focus: then somebody is reading it, and a
        screen reader would read out every frame that is played.
        """
        if not self._model.curves:
            return
        row = recorded_index(self._model.curves[0].times_s, time_s)
        self._model.mark(row)
        if not self.hasFocus() or not self.currentIndex().isValid():
            self.setCurrentIndex(self._model.index(row, max(0, self.currentIndex().column())))

    @property
    def marked_row(self) -> int:
        """The row of the shown time."""
        return self._model.marked_row

    def column_title(self, column: int) -> str:
        """The title of a column: the time, or the number, the name and the unit of a curve."""
        if column == 0:
            return self.tr("Time [s]")
        curve = self._model.curves[column - 1]
        text = self.tr("{number}: {name} [°C]")
        if not curve.interpolated:
            text = self.tr("{number} (voxel): {name} [°C]")
        return text.format(number=column, name=" ".join(curve.name.split()))

    def _fit_columns(self) -> None:
        """Give rows and columns the size that the font needs.

        A title can be cut, a value cannot. A long run is not measured whole: of a curve the lowest
        and the highest value count, and of the times some that are spread over the run.
        """
        line = self.fontMetrics().height()
        self.verticalHeader().setFixedWidth(2 * line)
        self.verticalHeader().setDefaultSectionSize(line + 3 * _GAP_PX)
        least, most = _COLUMN_WIDTH_PX
        header = self.horizontalHeader()
        for column in range(self._model.columnCount()):
            if column == 0:
                last = self._model.rowCount() - 1
                rows = np.unique(np.linspace(0, last, _WIDTH_SAMPLES).astype(int)).tolist()
            else:
                values = self._model.curves[column - 1].temperature_k
                rows = [int(values.argmin()), int(values.argmax())]
            cells = max(
                self.sizeHintForIndex(self._model.index(row, column)).width() for row in rows
            )
            title = min(header.sectionSizeHint(column), most)
            header.resizeSection(column, max(least, title, cells + 2 * _GAP_PX))

    def retranslate_ui(self) -> None:
        """Set every text in the current language."""
        self.setAccessibleName(self.tr("Recorded values of the thermocouples"))
        columns = self._model.columnCount()
        if columns:
            self._model.headerDataChanged.emit(Qt.Orientation.Horizontal, 0, columns - 1)
            self._fit_columns()
        self.viewport().update()

    def changeEvent(self, event: QEvent) -> None:
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()
        elif event.type() == QEvent.Type.FontChange and hasattr(self, "_model"):
            self._fit_columns()
        super().changeEvent(event)
