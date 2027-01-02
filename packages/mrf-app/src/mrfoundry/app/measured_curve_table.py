"""The table of a measured curve and the simulated temperature at the same times.

:class:`MeasuredCurveTablePage` lists the values of a
:class:`~mrfoundry.app.measured_curve.CurveComparison`. A cell is made when it is shown, so a file
with a million rows takes no more objects than a short one. Outside the time of the simulation
the row says so instead of a number. There is no mean and no verdict.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, Final

import numpy as np
from numpy.typing import NDArray
from PySide6.QtCore import QAbstractTableModel, QEvent, QModelIndex, QPersistentModelIndex, Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHeaderView,
    QLabel,
    QTableView,
    QVBoxLayout,
    QWidget,
)

from mrfoundry.app.measured_curve import CurveComparison
from mrfoundry.app.number_text import C_DECIMAL_POINT, localize_number
from mrfoundry.app.side_panel import plain_tool_tip
from mrfoundry.app.thermocouple_curves import celsius_text

__all__ = ["MeasuredCurveTablePage"]

_MIN_HEIGHT_PX: Final = 100
_CELL_MARGIN_PX: Final = 16
_ROW_MARGIN_PX: Final = 12
_WIDTH_SAMPLES: Final = 100
"""Rows whose times are measured for the width of a column."""
_TIME_DECIMALS: Final = (3, 9)
"""Least and most decimals of a time. At least those of the offset: a clock can count from 1970, and
a number of significant digits would round away whole seconds there."""
_MEASURED_TIME, _TIME, _MEASURED, _SIMULATED, _DIFFERENCE = range(5)
"""The columns, from left to right."""


def _time_text(times_s: NDArray[np.float64], row: int, decimal_point: str) -> str:
    """A time with enough decimals to differ from the ones before and after it."""
    near = times_s[max(0, row - 1) : row + 2].tolist()
    least, most = _TIME_DECIMALS
    decimals = next(
        (n for n in range(least, most) if len({f"{time_s:.{n}f}" for time_s in near}) == len(near)),
        most,
    )
    text = f"{float(times_s[row]):z.{decimals}f}".rstrip("0").rstrip(".")
    return localize_number(text, decimal_point)


class _ComparisonModel(QAbstractTableModel):
    def __init__(self, page: MeasuredCurveTablePage) -> None:
        super().__init__(page)
        self._page = page
        self.comparison: CurveComparison | None = None

    def rowCount(self, parent: QModelIndex | QPersistentModelIndex | None = None) -> int:
        inside = parent is not None and parent.isValid()
        return 0 if inside or self.comparison is None else len(self.comparison.time_s)

    def columnCount(self, parent: QModelIndex | QPersistentModelIndex | None = None) -> int:
        return 0 if parent is not None and parent.isValid() else _DIFFERENCE + 1

    def data(
        self,
        index: QModelIndex | QPersistentModelIndex,
        role: int = Qt.ItemDataRole.DisplayRole,
    ) -> Any:
        if not index.isValid() or self.comparison is None:
            return None
        if role == Qt.ItemDataRole.TextAlignmentRole:
            return Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        if role != Qt.ItemDataRole.DisplayRole:
            return None
        return self._page.cell_text(self.comparison, index.row(), index.column())

    def headerData(
        self,
        section: int,
        orientation: Qt.Orientation,
        role: int = Qt.ItemDataRole.DisplayRole,
    ) -> Any:
        if orientation == Qt.Orientation.Horizontal:
            if role == Qt.ItemDataRole.DisplayRole:
                return self._page.column_title(section)
            if role == Qt.ItemDataRole.ToolTipRole:
                return plain_tool_tip(self._page.column_title(section))
        return None

    def set_comparison(self, comparison: CurveComparison | None) -> None:
        self.beginResetModel()
        self.comparison = comparison
        self.endResetModel()


class MeasuredCurveTablePage(QWidget):
    """The values at each measured time, and above them what the difference is."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.decimal_point: Callable[[], str] = lambda: C_DECIMAL_POINT
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.explanation_label = QLabel(self)
        self.explanation_label.setTextFormat(Qt.TextFormat.PlainText)
        self.explanation_label.setWordWrap(True)
        layout.addWidget(self.explanation_label)
        self.table = QTableView(self)
        self.table.setObjectName("measuredCurveTable")
        self._model = _ComparisonModel(self)
        self.table.setModel(self._model)
        self.table.setMinimumHeight(_MIN_HEIGHT_PX)
        # One row: to select all of a long file would take seconds.
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        # Tab leaves the table; the arrow keys move in it.
        self.table.setTabKeyNavigation(False)
        # All rows have one height, so a long file does not have to be measured.
        self.table.verticalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Fixed)
        self.table.verticalHeader().hide()
        layout.addWidget(self.table, 1)
        self.retranslate_ui()

    def set_comparison(self, comparison: CurveComparison | None) -> None:
        """Show ``comparison``; the place in the table stays when it has as many rows."""
        bar = self.table.verticalScrollBar()
        before, place = self._model.rowCount(), bar.value()
        self._model.set_comparison(comparison)
        self._fit_columns()
        if self._model.rowCount() == before:
            bar.setValue(place)
        self._update_explanation()

    def column_title(self, column: int) -> str:
        """The title of a column with its unit."""
        return {
            _MEASURED_TIME: self.tr("Measured time [s]"),
            _TIME: self.tr("Time in the simulation [s]"),
            _MEASURED: self.tr("Measured [°C]"),
            _SIMULATED: self.tr("Simulated [°C]"),
            _DIFFERENCE: self.tr("Difference [K]"),
        }[column]

    def cell_text(self, comparison: CurveComparison, row: int, column: int) -> str:
        """The text of a cell."""
        point = self.decimal_point()
        if column == _MEASURED_TIME:
            return _time_text(comparison.measured_time_s, row, point)
        if column == _TIME:
            return _time_text(comparison.time_s, row, point)
        if column == _MEASURED:
            return celsius_text(float(comparison.measured_k[row]), point)
        if comparison.side[row]:
            if column == _DIFFERENCE:
                return self.tr("none")
            return self._outside_text(int(comparison.side[row]))
        if column == _SIMULATED:
            return celsius_text(float(comparison.simulated_k[row]), point)
        return localize_number(f"{float(comparison.difference_k[row]):+z.1f}", point)

    def _outside_text(self, side: int) -> str:
        return self.tr("before the simulation") if side < 0 else self.tr("after the simulation")

    def _fit_columns(self) -> None:
        """Give rows and columns the size that the font needs, without measuring every row."""
        metrics = self.table.fontMetrics()
        self.table.verticalHeader().setDefaultSectionSize(metrics.height() + _ROW_MARGIN_PX)
        comparison = self._model.comparison
        if comparison is None:
            return
        header = self.table.horizontalHeader()
        rows = set(np.linspace(0, len(comparison.time_s) - 1, _WIDTH_SAMPLES).astype(int).tolist())
        rows |= {int(comparison.measured_k.argmin()), int(comparison.measured_k.argmax())}
        if comparison.inside_count:
            for values in (comparison.simulated_k, comparison.difference_k):
                rows |= {int(np.nanargmin(values)), int(np.nanargmax(values))}
        for column in range(self._model.columnCount()):
            texts = [self.cell_text(comparison, row, column) for row in rows]
            if column == _SIMULATED:
                texts += [self._outside_text(side) for side in (-1, 1)]
            widest = max(map(metrics.horizontalAdvance, texts)) + _CELL_MARGIN_PX
            header.resizeSection(column, max(widest, header.sectionSizeHint(column)))

    def _update_explanation(self) -> None:
        comparison = self._model.comparison
        if comparison is None:
            self.explanation_label.setText("")
            return
        text = self.tr(
            "The difference is measured minus simulated. The simulated temperature is interpolated "
            "linearly between the two recorded steps around the measured time. Outside the time of "
            "the simulation there is no difference. Measured times within the simulation: {inside} "
            "of {total}."
        )
        self.explanation_label.setText(
            text.format(inside=comparison.inside_count, total=len(comparison.time_s))
        )

    def retranslate_ui(self) -> None:
        """Set every text in the current language."""
        self.table.setAccessibleName(self.tr("Measured and simulated temperatures"))
        self._model.headerDataChanged.emit(Qt.Orientation.Horizontal, 0, _DIFFERENCE)
        self._fit_columns()
        self._update_explanation()
        self.table.viewport().update()

    def changeEvent(self, event: QEvent) -> None:
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()
        elif event.type() == QEvent.Type.FontChange and hasattr(self, "_model"):
            self._fit_columns()
        super().changeEvent(event)
