"""Dock widget with the result of a gating calculation (ADR 0016).

:class:`GatingResultPanel` shows what :func:`mrfoundry.workflow.calculate_gating` returned: the
rows of :mod:`mrfoundry.app.gating_rows` with their labels, the ingate table and the warnings.
The panel calculates nothing: every number is a cell of those rows or a field of a warning, and
this module adds the translated labels and sentences. It also says what the reader must know to
judge the numbers: the model is not validated against measured pours, and the result is not
stored in the project.

Warnings
--------

The panel writes the sentences for the warnings of the gating rules and for every parameter
without a source itself, because a warning on the same quantity can mean something else in
another place (the loss coefficient of a calibration pour, for example). The window translates
the rest, those of the geometry steps and of the workflow (:attr:`GatingResultPanel.warning_text`).
The panel also says itself whether the entered ingate areas make the pour longer or shorter; without
the numbers for that, the general sentence of the window stays.
A warning that nobody translates is shown with its English message, never left out.

A sentence about one ingate does not say which one, so the panel puts the ingate in front of it.
The link comes from the values of the result, never from the English message.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from typing import Final

from PySide6.QtCore import QEvent, QRect, Qt, QTimer
from PySide6.QtGui import QFontMetrics, QResizeEvent
from PySide6.QtWidgets import (
    QAbstractItemView,
    QDockWidget,
    QHeaderView,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from mrfoundry.app.feeding_zone_panel import analysis_warning
from mrfoundry.app.feeding_zone_rows import MISSING
from mrfoundry.app.gating_rows import (
    GatingCell,
    GatingQuantity,
    GatingRow,
    GatingRowGroup,
    GatingRows,
    IngateRow,
    MissingSizing,
    gating_rows,
)
from mrfoundry.app.number_text import C_DECIMAL_POINT, localize_number
from mrfoundry.app.side_panel import (
    SelectableLabel,
    WrapAnywhereLabel,
    fit_width_to_body,
    set_scrollable_body,
)
from mrfoundry.core.units import format_significant, m2_to_cm2, m_to_mm
from mrfoundry.core.validity import Result, RuleWarning, WarningCode
from mrfoundry.project import AnalysisWarning
from mrfoundry.workflow import GatingCalculation, PourTimeMethod
from mrfoundry.workflow.gating import (
    DENSITY_LIQUID_QUANTITY,
    DENSITY_SOLID_QUANTITY,
    ENTERED_INGATE_AREA_ABOVE_SURFACE_QUANTITY,
    ENTERED_INGATE_AREA_QUANTITY,
    INGATE_ABOVE_METAL_QUANTITY,
    OPEN_INGATE_AREA_QUANTITY,
    POURED_MASS_QUANTITY,
)

__all__ = ["GatingResultPanel"]

# The quantities of the warnings of mrfoundry.rules.gating. This package does not depend on
# mrf-rules directly, so the names are repeated here; a test compares the two.
HEAD_QUANTITY: Final = "head_m"
HEAD_RATIO_QUANTITY: Final = "head_to_casting_height_above_gate_ratio"
POUR_TIME_COEFFICIENT_QUANTITY: Final = "pour_time_coefficient_s_per_sqrt_kg"
POUR_TIME_CHART_QUANTITY: Final = "pour_time_chart"
POUR_TIME_CHART_MASS_QUANTITY: Final = "pour_time_chart_mass_kg"
LOSS_COEFFICIENT_QUANTITY: Final = "loss_coefficient"
GRAVITY_QUANTITY: Final = "gravity_m_per_s2"
MOLD_CLASS_QUANTITY: Final = "mold_class"
GATING_RATIO_QUANTITY: Final = "gating_ratio"
VELOCITY_LIMIT_QUANTITY: Final = "ingate_velocity_limit_m_per_s"
INGATE_VELOCITY_QUANTITY: Final = "ingate_velocity_m_per_s"
FILTER_CAPACITY_QUANTITY: Final = "filter_capacity_kg_per_m2"
FILTER_TO_CHOKE_RATIO_QUANTITY: Final = "filter_to_choke_ratio"
CHOKE_QUANTITY: Final = "choke_element"

_PANEL_MIN_WIDTH_PX = 360
_WRAP_WIDTH_PX = 300
"""A word of a warning wider than this breaks at any character; less than the narrowest body."""
_QUANTITY_MIN_WIDTH_PX = 160
"""Narrowest quantity column; its labels wrap."""
_CELL_MARGIN_PX = 4
"""Space around the text of a heading that spans the table."""
_VALUE_COLUMNS = 3
_INGATE_COLUMNS = 7
_TEXT_DIGITS = 6
"""Significant digits of a number in a warning, as in the messages of the calculation."""
_EXACT_DIGITS = 17
"""Significant digits that tell any two different floats apart."""
_UNIT_TEXTS: Final = {"cm2": "cm²", "cm3/s": "cm³/s"}
"""The ASCII unit names of the rows that the panel writes with a superscript."""


def _unit_text(cell: GatingCell) -> str:
    return _UNIT_TEXTS.get(cell.unit, cell.unit)


def _item(text: str, *, number: bool = False) -> QTableWidgetItem:
    item = QTableWidgetItem(text)
    side = Qt.AlignmentFlag.AlignRight if number else Qt.AlignmentFlag.AlignLeft
    item.setTextAlignment(Qt.AlignmentFlag.AlignVCenter | side)
    return item


class _FullHeightTable(QTableWidget):
    """Read-only table that shows all its rows: the panel scrolls, the table does not.

    One scroll bar for the whole panel, so nothing is hidden inside a table in a small window.
    """

    def __init__(self, columns: int, parent: QWidget) -> None:
        super().__init__(0, columns, parent)
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        # Read-only: Tab moves on to the next widget; the arrow keys still move inside.
        self.setTabKeyNavigation(False)
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.verticalHeader().hide()
        header = self.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        # Measure every row, not only the visible ones.
        header.setResizeContentsPrecision(-1)
        self.verticalHeader().setResizeContentsPrecision(-1)
        # The rows wrap at the final column widths, which the header sets only after the table
        # was resized: the height follows once the pending events are done.
        self._fit_timer = QTimer(self)
        self._fit_timer.setSingleShot(True)
        self._fit_timer.setInterval(0)
        self._fit_timer.timeout.connect(self._fit_height)
        header.sectionResized.connect(self.fit_height)

    def column_width_hint(self, column: int) -> int:
        """The width that ``column`` needs for its header and its cells."""
        header = self.horizontalHeader()
        return max(
            header.minimumSectionSize(),
            header.sectionSizeHint(column),
            self.sizeHintForColumn(column),
        )

    def fit_height(self) -> None:
        """Give every row the height of its wrapped text, and the table that of its rows, as
        soon as the columns have their widths."""
        self._fit_timer.start()

    def _fit_height(self) -> None:
        self.resizeRowsToContents()
        for row in range(self.rowCount()):
            # Qt wraps the text of a spanned cell at the width of its first column only.
            item = self.item(row, 0)
            if item is not None and self.columnSpan(row, 0) > 1:
                self.setRowHeight(row, self._spanned_height(item))
        header = self.horizontalHeader().sizeHint().height()
        self.setFixedHeight(header + self.verticalHeader().length() + 2 * self.frameWidth())

    def _spanned_height(self, item: QTableWidgetItem) -> int:
        """The height of a heading that spans the whole table."""
        width = self.viewport().width() - 2 * _CELL_MARGIN_PX
        text = QFontMetrics(item.font()).boundingRect(
            QRect(0, 0, width, 0), Qt.TextFlag.TextWordWrap, item.text()
        )
        return max(self.verticalHeader().minimumSectionSize(), text.height() + 2 * _CELL_MARGIN_PX)

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self.fit_height()


class GatingResultPanel(QDockWidget):
    """Dock widget with the values, the ingates and the warnings of one gating calculation.

    Every user-visible string is set in :meth:`retranslate_ui`.
    """

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("gatingResultPanel")
        self.setAllowedAreas(
            Qt.DockWidgetArea.LeftDockWidgetArea | Qt.DockWidgetArea.RightDockWidgetArea
        )
        self._result: Result[GatingCalculation] | None = None
        self._rows: GatingRows | None = None
        # The widths depend on the font, which the tables get after the panel.
        self._font_timer = QTimer(self)
        self._font_timer.setSingleShot(True)
        self._font_timer.setInterval(0)
        self._font_timer.timeout.connect(self.retranslate_ui)
        self.warning_text: Callable[[AnalysisWarning], str] | None = None
        """Translates a warning that is not one of the gating rules (set by the window); the
        English message when ``None``."""
        self.decimal_point: Callable[[], str] = lambda: C_DECIMAL_POINT
        """Decimal separator of the UI language (set by the window); a dot by default."""

        body = QWidget(self)
        body.setMinimumWidth(_PANEL_MIN_WIDTH_PX)
        layout = QVBoxLayout(body)
        self.validation_label = self._label(body)
        layout.addWidget(self.validation_label)
        self.stored_label = self._label(body)
        layout.addWidget(self.stored_label)
        self.note_label = self._label(body)
        self.note_label.hide()
        layout.addWidget(self.note_label)
        self.summary_label = self._label(body)
        layout.addWidget(self.summary_label)
        self.value_table = _FullHeightTable(_VALUE_COLUMNS, body)
        self.value_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        layout.addWidget(self.value_table)
        self.ingates_label = self._label(body)
        layout.addWidget(self.ingates_label)
        self.ingate_table = _FullHeightTable(_INGATE_COLUMNS, body)
        layout.addWidget(self.ingate_table)
        # The English message of a warning can hold a long source key.
        self.warnings_label = WrapAnywhereLabel(body)
        self.warnings_label.wrap_width_px = _WRAP_WIDTH_PX
        layout.addWidget(self.warnings_label)
        layout.addStretch(1)
        self.scroll_area = set_scrollable_body(self, body)
        for table in (self.value_table, self.ingate_table):
            table.currentItemChanged.connect(self._show_current_item)
        self.retranslate_ui()

    @staticmethod
    def _label(parent: QWidget) -> SelectableLabel:
        label = SelectableLabel(parent)
        label.setTextFormat(Qt.TextFormat.PlainText)
        label.setWordWrap(True)
        return label

    # -- state -------------------------------------------------------------------------

    @property
    def result(self) -> Result[GatingCalculation] | None:
        """The result shown, or ``None``."""
        return self._result

    def set_result(self, result: Result[GatingCalculation] | None) -> None:
        """Show ``result`` of a gating calculation with its warnings (or clear the panel)."""
        self._result = result
        self.retranslate_ui()

    def set_note(self, text: str) -> None:
        """Show ``text`` of the window above the result, such as where an input came from.

        The window sets it again after a language switch; an empty text hides the line.
        """
        if text != self.note_label.text():
            self.note_label.setText(text)
            self.note_label.setVisible(bool(text))

    def _show_current_item(self, item: QTableWidgetItem | None) -> None:
        """Scroll the panel to the row the keyboard moved to: the tables do not scroll."""
        table = None if item is None else item.tableWidget()
        body = self.scroll_area.widget()
        if item is None or table is None or body is None or not table.hasFocus():
            return
        rect = table.visualItemRect(item)
        center = table.viewport().mapTo(body, rect.center())
        self.scroll_area.ensureVisible(center.x(), center.y(), 0, rect.height())

    # -- texts -------------------------------------------------------------------------

    def changeEvent(self, event: QEvent) -> None:
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()
        super().changeEvent(event)
        # Qt may send a font change from the base constructor, before the timer exists.
        if event.type() in (QEvent.Type.FontChange, QEvent.Type.StyleChange) and hasattr(
            self, "_font_timer"
        ):
            self._font_timer.start()

    def retranslate_ui(self) -> None:
        """Set every user-visible string in the current language."""
        result = self._result
        self._rows = None if result is None else gating_rows(result.value, self.decimal_point())
        self.setWindowTitle(self.tr("Gating calculation"))
        self.validation_label.setText(self.validation_text())
        self.stored_label.setText(self.stored_text())
        self.summary_label.setText(self.summary_text())
        self.value_table.setAccessibleName(self.tr("Values of the gating calculation"))
        self.ingate_table.setAccessibleName(self.tr("Ingates"))
        self._fill_value_table()
        self._fill_ingate_table()
        self.ingates_label.setText(self.ingates_text())
        self.warnings_label.set_full_text(self.warnings_text())
        shown = result is not None
        for widget in (
            self.value_table,
            self.ingates_label,
            self.ingate_table,
            self.warnings_label,
        ):
            widget.setVisible(shown)
        fit_width_to_body(self.scroll_area)

    def validation_text(self) -> str:
        """Return the note that the model is not validated."""
        return self.tr(
            "This model is not validated against measured pours. It is a quasi-steady hydraulic "
            "calculation, not a filling simulation."
        )

    def stored_text(self) -> str:
        """Return the note that the result is not saved in the project."""
        return self.tr("Not stored in the project: saving the project does not save this result.")

    def summary_text(self) -> str:
        """Return the method of the pour time, the choke, the filter criterion and the reason
        for missing rows, with the number of warnings."""
        result, rows = self._result, self._rows
        if result is None or rows is None:
            return self.tr("No gating calculation yet.")
        lines = []
        if rows.missing_sizing is not None:
            lines.append(self.missing_sizing_text(rows.missing_sizing))
        else:
            lines.append(
                self.tr("Pour time: {method}.").format(
                    method=self.pour_time_method_text(rows.pour_time_method)
                )
            )
        if rows.choke_element is not None:
            lines.append(
                self.tr("Choke by the gating ratio: {element}.").format(
                    element=self.choke_element_text(rows.choke_element)
                )
            )
            # The choke of the ratio must not be read as the smallest element then.
            lines += [
                self.tr(
                    "The entered ingate areas change this: another element can be the smallest, or "
                    "the choke has another size. {warning}"
                ).format(warning=self._warning_sentence(warning))
                for warning in result.warnings
                if warning.quantity == ENTERED_INGATE_AREA_QUANTITY
            ]
            lines += [
                self._warning_sentence(warning)
                for warning in result.warnings
                if warning.quantity == OPEN_INGATE_AREA_QUANTITY
            ]
        if rows.governing_filter_criterion is not None:
            lines.append(
                self.tr("The filter area follows from {criterion}.").format(
                    criterion=self.filter_criterion_text(rows.governing_filter_criterion)
                )
            )
        if result.warnings:
            lines.append(
                self.tr("Number of warnings, listed below: {count}").format(
                    count=len(result.warnings)
                )
            )
        return "\n".join(lines)

    def missing_sizing_text(self, reason: MissingSizing) -> str:
        """Return why the choke and everything after it are missing."""
        texts = {
            MissingSizing.MASS_OUTSIDE_POUR_TIME_CHART: self.tr(
                "The pour time chart does not cover the mass, and a chart is never extrapolated. "
                "Without a pour time there is no flow, no choke, no areas, no ingate velocities "
                "and no filter areas."
            )
        }
        return texts[reason]

    def pour_time_method_text(self, method: PourTimeMethod) -> str:
        """Return where the pour time comes from."""
        texts = {
            PourTimeMethod.SQRT_MASS: self.tr("from the square root of the mass"),
            PourTimeMethod.CHART: self.tr("from the pour time chart of the foundry"),
            PourTimeMethod.MANUAL: self.tr("entered by the engineer"),
        }
        return texts[method]

    def choke_element_text(self, element: str) -> str:
        """Return the name of a ``mrfoundry.rules.gating.GatingElement`` value."""
        texts = {
            "sprue_bottom": self.tr("sprue bottom"),
            "runner": self.tr("runner"),
            "ingate": self.tr("ingates (their total area)"),
        }
        return texts[element]

    def filter_criterion_text(self, criterion: str) -> str:
        """Return the name of a ``mrfoundry.rules.gating.FilterCriterion`` value."""
        texts = {
            "capacity": self.tr("the filter capacity"),
            "choke": self.tr("the ratio of the filter area to the choke area"),
        }
        return texts[criterion]

    def group_label(self, group: GatingRowGroup) -> str:
        """Return the heading of a section of the value table."""
        texts = {
            GatingRowGroup.HEIGHTS: self.tr("Levels and heights"),
            GatingRowGroup.EFFECTIVE_HEAD: self.tr("Effective head"),
            GatingRowGroup.MASSES: self.tr("Masses"),
            GatingRowGroup.POUR: self.tr("Pour"),
            GatingRowGroup.CHOKE: self.tr("Choke"),
            GatingRowGroup.AREAS: self.tr("Areas by the gating ratio"),
            GatingRowGroup.FILTERS: self.tr("Filters"),
        }
        return texts[group]

    def quantity_label(self, quantity: GatingQuantity) -> str:
        """Return the label of a quantity, without the riser number and the comparison mark."""
        name = GatingQuantity
        texts = {
            name.CASTING_HEIGHT: self.tr("Casting height"),
            name.CASTING_HEIGHT_ABOVE_GATE: self.tr(
                "Casting height above the reference gate level"
            ),
            name.BOTTOM_LEVEL: self.tr("Level of the casting bottom"),
            name.TOP_LEVEL: self.tr("Level of the casting top"),
            name.GATE_LEVEL: self.tr("Reference gate level"),
            name.METAL_LEVEL: self.tr("Metal level"),
            name.HEAD: self.tr("Metal head"),
            name.EFFECTIVE_HEAD: self.tr("Effective head from the real shape"),
            name.LITERATURE_EFFECTIVE_HEAD: self.tr("Literature effective head"),
            name.FILLED_VOLUME_FRACTION: self.tr("Filled volume fraction"),
            name.LEVEL_REACHED_ABOVE_GATE: self.tr(
                "Level the metal reaches in the casting, above the reference gate level"
            ),
            name.PEAK_TO_MEAN_FLOW_RATIO: self.tr("Peak-to-mean flow ratio"),
            name.CASTING_MASS: self.tr("Casting mass"),
            name.RISER_MASS: self.tr("Riser mass"),
            name.GATING_MASS: self.tr("Gating system mass"),
            name.GROSS_POURED_MASS: self.tr("Gross poured mass"),
            name.YIELD_FRACTION: self.tr("Yield"),
            name.POUR_TIME: self.tr("Pour time"),
            name.FLOW: self.tr("Mean volume flow"),
            name.CHOKE_AREA: self.tr("Choke area"),
            name.LITERATURE_CHOKE_AREA: self.tr("Choke area from the literature effective head"),
            name.CHOKE_TO_LITERATURE_CHOKE_RATIO: self.tr(
                "Choke area over that from the literature effective head"
            ),
            name.SPRUE_BOTTOM_AREA: self.tr("Sprue bottom area"),
            name.RUNNER_AREA: self.tr("Runner area"),
            name.INGATE_TOTAL_AREA: self.tr("Total ingate area by the gating ratio"),
            name.FILTER_AREA_FROM_CAPACITY: self.tr("Area of one filter from its capacity"),
            name.FILTER_AREA_FROM_CHOKE: self.tr("Area of one filter from the choke area"),
            name.FILTER_AREA_REQUIRED: self.tr("Required area of one filter"),
        }
        return texts[quantity]

    def row_label(self, row: GatingRow) -> str:
        """Return the label of ``row`` with the number of a riser and the comparison mark."""
        label = self.quantity_label(row.quantity)
        if row.number is not None:
            label = self.tr("{quantity}, no. {number}").format(quantity=label, number=row.number)
        if row.comparison:
            label = self.tr("{quantity} (for comparison only)").format(quantity=label)
        return label

    def limit_check_text(self, ingate: IngateRow) -> str:
        """Return whether the velocity is above its limit, or that the ingate is left out."""
        if ingate.left_out:
            return self.tr("left out")
        if ingate.exceeds_limit is None:
            return MISSING
        return self.tr("above the limit") if ingate.exceeds_limit else self.tr("within the limit")

    def ingates_text(self) -> str:
        """Return the heading of the ingate table."""
        if self._rows is None:
            return ""
        return self.tr(
            "Ingates (the level is relative to the reference gate level, the flow and the "
            "velocity are means over the pour):"
        )

    # -- tables ------------------------------------------------------------------------

    def _fill_value_table(self) -> None:
        table = self.value_table
        table.setHorizontalHeaderLabels([self.tr("Quantity"), self.tr("Value"), self.tr("Unit")])
        table.setRowCount(0)
        rows = self._rows
        if rows is not None:
            for group in GatingRowGroup:
                members = rows.group(group)
                if not members:
                    continue
                heading = _item(self.group_label(group))
                font = heading.font()
                font.setBold(True)
                heading.setFont(font)
                line = table.rowCount()
                table.insertRow(line)
                table.setItem(line, 0, heading)
                table.setSpan(line, 0, 1, _VALUE_COLUMNS)
                for row in members:
                    line = table.rowCount()
                    table.insertRow(line)
                    table.setItem(line, 0, _item(self.row_label(row)))
                    table.setItem(line, 1, _item(row.cell.text, number=True))
                    table.setItem(line, 2, _item(_unit_text(row.cell)))
        table.setMinimumWidth(
            _QUANTITY_MIN_WIDTH_PX
            + sum(table.column_width_hint(column) for column in range(1, _VALUE_COLUMNS))
            + 2 * table.frameWidth()
        )
        table.fit_height()

    def _fill_ingate_table(self) -> None:
        table = self.ingate_table
        ingates: tuple[IngateRow, ...] = () if self._rows is None else self._rows.ingates
        # The unit goes below the name, so that the table fits beside the 3D view.
        table.setHorizontalHeaderLabels(
            [
                self.tr("Ingate"),
                self.tr("Level\n(mm)"),
                self.tr("Area\n(cm²)"),
                self.tr("Flow\n(cm³/s)"),
                self.tr("Velocity\n(m/s)"),
                self.tr("Limit\n(m/s)"),
                self.tr("Velocity check"),
            ]
        )
        # Every new cell would measure its whole column again while the columns fit their contents.
        header = table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.Fixed)
        table.setRowCount(len(ingates))
        for line, ingate in enumerate(ingates):
            cells = (
                ingate.level_above_gate,
                ingate.area,
                ingate.flow,
                ingate.velocity,
                ingate.velocity_limit,
            )
            table.setItem(line, 0, _item(str(ingate.number), number=True))
            for column, cell in enumerate(cells, start=1):
                table.setItem(line, column, _item(cell.text, number=True))
            check = _item(self.limit_check_text(ingate))
            if ingate.exceeds_limit:
                font = check.font()
                font.setBold(True)
                check.setFont(font)
            table.setItem(line, _INGATE_COLUMNS - 1, check)
        header.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(_INGATE_COLUMNS - 1, QHeaderView.ResizeMode.Stretch)
        table.setMinimumWidth(
            sum(table.column_width_hint(column) for column in range(_INGATE_COLUMNS))
            + 2 * table.frameWidth()
        )
        table.fit_height()

    # -- warnings ----------------------------------------------------------------------

    def warnings_text(self) -> str:
        """Return all warnings of the result, or a note that there are none."""
        result = self._result
        if result is None:
            return ""
        if not result.warnings:
            return self.tr("No warnings.")
        lines = [self.tr("Warnings:")]
        ingates = self._warned_ingates(result)
        for index, warning in enumerate(result.warnings):
            sentence = self._warning_sentence(warning, ingates.get(index))
            if index in ingates:
                sentence = self.tr("Ingate {number}: {warning}").format(
                    number=ingates[index].number, warning=sentence
                )
            lines.append(f"• {sentence}")
        return "\n".join(lines)

    def _warned_ingates(self, result: Result[GatingCalculation]) -> dict[int, IngateRow]:
        """The ingate that a warning is about, by the index of the warning.

        The value of such a warning is the velocity of the ingate, or its level relative to the
        metal level. Ingates with equal values are taken in their order, that of the warnings.
        """
        if self._rows is None:
            return {}
        head_m = result.value.head_m
        keys: list[tuple[str, float, IngateRow]] = []
        for row, placement in zip(self._rows.ingates, result.value.ingates, strict=True):
            above_metal_m = placement.level_above_gate_m - head_m
            keys.append((INGATE_ABOVE_METAL_QUANTITY, above_metal_m, row))
            if row.exceeds_limit and row.velocity.value_si is not None:
                keys.append((INGATE_VELOCITY_QUANTITY, row.velocity.value_si, row))
        found: dict[int, IngateRow] = {}
        for index, warning in enumerate(result.warnings):
            for key in keys:
                if key[:2] == (warning.quantity, warning.value):
                    found[index] = key[2]
                    keys.remove(key)
                    break
        return found

    def _warning_sentence(self, warning: RuleWarning, ingate: IngateRow | None = None) -> str:
        """The sentence of ``warning`` in the UI language, or else its English message."""
        text = self._rule_warning_text(warning, ingate)
        if text is None and self.warning_text is not None and not self._is_own(warning):
            text = self.warning_text(analysis_warning(warning))
        return text or warning.message

    @staticmethod
    def _is_own(warning: RuleWarning) -> bool:
        """Whether the window must not translate ``warning``: it would take it for another one."""
        return (
            warning.code is WarningCode.MISSING_SOURCE
            or warning.quantity == LOSS_COEFFICIENT_QUANTITY
        )

    def _number(self, value: float, digits: int = _TEXT_DIGITS) -> str:
        if math.isinf(value):
            return "∞" if value > 0.0 else "-∞"
        return localize_number(format_significant(value, digits), self.decimal_point())

    def _numbers(self, value: float, *bounds: float) -> tuple[str, ...]:
        """``value`` and the bounds of its range, with more digits where the usual ones would
        write the value and a different bound as the same number."""
        for digits in range(_TEXT_DIGITS, _EXACT_DIGITS + 1):
            texts = tuple(self._number(number, digits) for number in (value, *bounds))
            if all(
                text != texts[0] or bound == value
                for text, bound in zip(texts[1:], bounds, strict=True)
            ):
                break
        return texts

    def _rule_warning_text(self, warning: RuleWarning, ingate: IngateRow | None) -> str | None:
        """The sentence of a warning of the gating rules, ``None`` for any other warning."""
        value, valid = warning.value, warning.valid_range
        if warning.code is WarningCode.MISSING_SOURCE:
            parameter = self.parameter_text(warning.quantity, value)
            if parameter is None:
                return None
            return self.tr(
                "Given without a source: {parameter}. The result has low confidence."
            ).format(parameter=parameter)
        if warning.code is WarningCode.UNVERIFIED_THRESHOLD:
            if warning.quantity != VELOCITY_LIMIT_QUANTITY or value is None:
                return None
            return self.tr(
                "The ingate velocity limit of {limit} m/s has no verified source for this alloy "
                "family, so the velocity check has low confidence."
            ).format(limit=self._number(value))
        if warning.code is WarningCode.INGATE_VELOCITY_EXCEEDED:
            if ingate is None:
                return None
            return self.tr(
                "the velocity of {velocity} m/s is above the limit of {limit} m/s."
            ).format(velocity=ingate.velocity.text, limit=ingate.velocity_limit.text)
        if warning.code is WarningCode.FILTER_REQUIRES_SPRUE_CHOKE:
            return self.tr(
                "The gating system has a filter, but its smallest element is not the sprue "
                "bottom. With a filter the sprue bottom must remain the choke."
            )
        if warning.quantity == MOLD_CLASS_QUANTITY:
            if warning.code is WarningCode.LOW_CONFIDENCE:
                return self.tr("For a permanent mold the choke area has low confidence.")
            return self.tr(
                "The choke formula is stated for gravity pouring into sand molds, but the mold is "
                "a permanent mold."
            )
        if warning.quantity == POURED_MASS_QUANTITY:
            return self._poured_mass_text()
        if warning.code is not WarningCode.OUT_OF_RANGE or value is None or valid is None:
            return None
        if warning.quantity == HEAD_QUANTITY:
            head, top = self._numbers(m_to_mm(value), m_to_mm(valid.min))
            return self.tr(
                "The metal level is below the top of the casting, so the casting cannot fill: the "
                "metal head is {head} mm, and the top is {top} mm above the reference gate level. "
                "The effective head is that of the part that fills."
            ).format(head=head, top=top)
        if warning.quantity == HEAD_RATIO_QUANTITY:
            ratio, minimum = self._numbers(value, valid.min)
            return self.tr(
                "Literature effective head, for comparison only and not used for the choke: the "
                "metal head over the casting height above the reference gate level is {ratio}, "
                "below {minimum}. With a metal level this low the literature formula makes the "
                "choke of a casting with a constant cross-section too small."
            ).format(ratio=ratio, minimum=minimum)
        if warning.quantity == POUR_TIME_CHART_MASS_QUANTITY:
            mass, low, high = self._numbers(value, valid.min, valid.max)
            return self.tr(
                "The mass of {mass} kg is outside the pour time chart, which covers {low} to "
                "{high} kg, and a chart is never extrapolated."
            ).format(mass=mass, low=low, high=high)
        if warning.quantity == LOSS_COEFFICIENT_QUANTITY:
            shown, low, high = self._numbers(value, valid.min, valid.max)
            return self.tr(
                "The loss coefficient of {value} is outside the validity range stated with it, "
                "{low} to {high}."
            ).format(value=shown, low=low, high=high)
        if warning.quantity == ENTERED_INGATE_AREA_ABOVE_SURFACE_QUANTITY and value > valid.max:
            total, surface = self._numbers(m2_to_cm2(value), m2_to_cm2(valid.max))
            return self.tr(
                "The entered areas of all ingates together, {total} cm², are larger than the whole "
                "surface of the casting, {surface} cm². Ingates of this size cannot exist: check "
                "the unit in which the areas were entered (cm² in the input panel, m² in the input "
                "file). An ingate velocity calculated from a wrong area, and its velocity check, "
                "have no meaning until the areas are corrected."
            ).format(total=total, surface=surface)
        if warning.quantity == OPEN_INGATE_AREA_QUANTITY and value < valid.min:
            total, choke = self._numbers(m2_to_cm2(value), m2_to_cm2(valid.min))
            return self.tr(
                "The ingates below the metal level, with their areas from the gating ratio "
                "{total} cm² in total, are narrower than the calculated choke of {choke} cm². They "
                "are the smallest element of the gating system, because the choke by the gating "
                "ratio counts all ingates, also those left out. At the calculated effective head "
                "the flow is smaller than the calculated flow, for which the ingate velocities are "
                "given."
            ).format(total=total, choke=choke)
        # The total is compared as the calculation did: below the range the smallest element is
        # narrower than the choke, above it wider. Its own area is only in the English message.
        # The total has only the ingates that are not left out.
        some_left_out = self._rows is not None and any(row.left_out for row in self._rows.ingates)
        # When a part of the poured mass may stay out of the mold, the pour time is not known.
        whole_mass_can_fill = (
            self._result is not None and self._result.value.whole_poured_mass_can_fill
        )
        if warning.quantity == ENTERED_INGATE_AREA_QUANTITY and value < valid.min:
            total, choke = self._numbers(m2_to_cm2(value), m2_to_cm2(valid.min))
            if not whole_mass_can_fill:
                if some_left_out:
                    return self.tr(
                        "With the entered areas of the ingates below the metal level, {total} cm² "
                        "in total, the smallest element of the gating system is narrower than the "
                        "calculated choke of {choke} cm², so at the calculated effective head the "
                        "flow is smaller than the calculated flow."
                    ).format(total=total, choke=choke)
                return self.tr(
                    "With the entered ingate areas, {total} cm² in total, the smallest element of "
                    "the gating system is narrower than the calculated choke of {choke} cm², so at "
                    "the calculated effective head the flow is smaller than the calculated flow."
                ).format(total=total, choke=choke)
            if some_left_out:
                return self.tr(
                    "With the entered areas of the ingates below the metal level, {total} cm² in "
                    "total, the smallest element of the gating system is narrower than the "
                    "calculated choke of {choke} cm², so the pour takes more time than the "
                    "requested pour time."
                ).format(total=total, choke=choke)
            return self.tr(
                "With the entered ingate areas, {total} cm² in total, the smallest element of the "
                "gating system is narrower than the calculated choke of {choke} cm², so the pour "
                "takes more time than the requested pour time."
            ).format(total=total, choke=choke)
        if warning.quantity == ENTERED_INGATE_AREA_QUANTITY and value > valid.max:
            total, choke = self._numbers(m2_to_cm2(value), m2_to_cm2(valid.max))
            if not whole_mass_can_fill:
                if some_left_out:
                    return self.tr(
                        "With the entered areas of the ingates below the metal level, {total} cm² "
                        "in total, the smallest element of the gating system is wider than the "
                        "calculated choke of {choke} cm², so at the calculated effective head the "
                        "flow is larger than the calculated flow."
                    ).format(total=total, choke=choke)
                return self.tr(
                    "With the entered ingate areas, {total} cm² in total, the smallest element of "
                    "the gating system is wider than the calculated choke of {choke} cm², so at "
                    "the calculated effective head the flow is larger than the calculated flow."
                ).format(total=total, choke=choke)
            if some_left_out:
                return self.tr(
                    "With the entered areas of the ingates below the metal level, {total} cm² in "
                    "total, the smallest element of the gating system is wider than the "
                    "calculated choke of {choke} cm², so the pour takes less time than the "
                    "requested pour time."
                ).format(total=total, choke=choke)
            return self.tr(
                "With the entered ingate areas, {total} cm² in total, the smallest element of the "
                "gating system is wider than the calculated choke of {choke} cm², so the pour "
                "takes less time than the requested pour time."
            ).format(total=total, choke=choke)
        return None

    def _poured_mass_text(self) -> str | None:
        """The sentence about a casting that fills only in part, with what is too large then.

        ``None`` without a pour time: there is no choke and no flow, and the sentence of the window
        names none.
        """
        sizing = None if self._result is None else self._result.value.sizing
        if sizing is None:
            return None
        if sizing.velocities is None:
            return self.tr(
                "The metal level is too low to fill the casting, but the poured mass is that of "
                "the whole casting. The choke and the flow are larger than needed to fill the part "
                "that fills in the pour time."
            )
        return self.tr(
            "The metal level is too low to fill the casting, but the poured mass is that of "
            "the whole casting. The choke, the flow and the ingate velocities are larger than "
            "needed to fill the part that fills in the pour time."
        )

    def parameter_text(self, quantity: str, value: float | None) -> str | None:
        """Return the name of an input parameter with its value, ``None`` for an unknown one."""
        names = {
            DENSITY_LIQUID_QUANTITY: self.tr("density of the liquid metal, {value} kg/m³"),
            DENSITY_SOLID_QUANTITY: self.tr("density of the solid metal, {value} kg/m³"),
            POUR_TIME_COEFFICIENT_QUANTITY: self.tr("pour time coefficient, {value} s/√kg"),
            POUR_TIME_CHART_QUANTITY: self.tr("pour time chart"),
            LOSS_COEFFICIENT_QUANTITY: self.tr("loss coefficient, {value}"),
            GRAVITY_QUANTITY: self.tr("gravitational acceleration, {value} m/s²"),
            GATING_RATIO_QUANTITY: self.tr("gating ratio"),
            VELOCITY_LIMIT_QUANTITY: self.tr("ingate velocity limit, {value} m/s"),
            FILTER_CAPACITY_QUANTITY: self.tr("filter capacity, {value} kg/m²"),
            FILTER_TO_CHOKE_RATIO_QUANTITY: self.tr(
                "ratio of the filter area to the choke area, {value}"
            ),
        }
        name = names.get(quantity)
        if name is None:
            return None
        return name.format(value="?" if value is None else self._number(value))
