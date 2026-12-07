"""Dock widget with the hot spots and feeding zones of the shown analysis (ADR 0011, proposed).

The panel shows what :func:`mrfoundry.workflow.analyze_hot_spots` found: the zone table, the
necks between touching zones and the warnings, with the notes a reader needs to judge the
numbers (the method is geometric; the result is not stored in the project yet). The numbers
are texts from :mod:`mrfoundry.app.feeding_zone_rows`, so the table and the ``mrf hot-spots``
command show the same digits; this module adds the translated headers and sentences.

The panel holds no 3D data: choosing a row emits :attr:`FeedingZonePanel.zone_selected` and
the window highlights the marker (:mod:`mrfoundry.app.feeding_zone_view`).

Every user-visible string is set in :meth:`FeedingZonePanel.retranslate_ui`.
"""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import QEvent, Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QDockWidget,
    QHeaderView,
    QLabel,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from mrfoundry.app.feeding_zone_rows import (
    NeckRow,
    ZoneRow,
    length_mm_text,
    neck_rows,
    zone_rows,
)
from mrfoundry.app.hot_spot_cost import HotSpotCost
from mrfoundry.app.hot_spot_markers import zone_color_rgb
from mrfoundry.app.number_text import C_DECIMAL_POINT, localize_number
from mrfoundry.app.side_panel import fit_width_to_body, set_scrollable_body
from mrfoundry.project import AnalysisWarning
from mrfoundry.workflow import FeedingZoneAnalysis

__all__ = ["NO_ZONE", "FeedingZonePanel"]

NO_ZONE = 0
"""Value of :attr:`FeedingZonePanel.zone_selected` when no row is chosen (zones start at 1)."""

_PANEL_MIN_WIDTH_PX = 420
_ZONE_TABLE_ROWS_SHOWN = 6
_NECK_TABLE_ROWS_SHOWN = 4
_BYTES_PER_GIB = 1024**3
_ZONE_COLUMNS = 10


class FeedingZonePanel(QDockWidget):
    """Dock widget with the zone table, the necks and the warnings of one analysis."""

    zone_selected = Signal(int)
    """The user chose a zone row (its label), or none (:data:`NO_ZONE`)."""
    markers_visible_changed = Signal(bool)
    """The user switched the markers in the 3D view on or off."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("feedingZonePanel")
        self.setAllowedAreas(
            Qt.DockWidgetArea.BottomDockWidgetArea
            | Qt.DockWidgetArea.LeftDockWidgetArea
            | Qt.DockWidgetArea.RightDockWidgetArea
        )
        self._analysis: FeedingZoneAnalysis | None = None
        self.warning_text: Callable[[AnalysisWarning], str] | None = None
        """Translates a warning (set by the window); the English message when ``None``."""
        self.decimal_point: Callable[[], str] = lambda: C_DECIMAL_POINT
        """Decimal separator of the UI language (set by the window); a dot by default."""

        body = QWidget(self)
        body.setMinimumWidth(_PANEL_MIN_WIDTH_PX)
        layout = QVBoxLayout(body)
        self.method_label = self._label(body)
        layout.addWidget(self.method_label)
        self.stored_label = self._label(body)
        layout.addWidget(self.stored_label)
        self.summary_label = self._label(body)
        layout.addWidget(self.summary_label)
        self.markers_check = QCheckBox(body)
        self.markers_check.setChecked(True)
        layout.addWidget(self.markers_check)

        self.zone_table = QTableWidget(0, _ZONE_COLUMNS, body)
        self._set_up_table(self.zone_table, _ZONE_TABLE_ROWS_SHOWN)
        layout.addWidget(self.zone_table)
        self.necks_label = self._label(body)
        layout.addWidget(self.necks_label)
        self.neck_table = QTableWidget(0, 3, body)
        self._set_up_table(self.neck_table, _NECK_TABLE_ROWS_SHOWN)
        layout.addWidget(self.neck_table)
        self.warnings_label = self._label(body)
        layout.addWidget(self.warnings_label)
        layout.addStretch(1)
        self.scroll_area = set_scrollable_body(self, body)

        self.zone_table.itemSelectionChanged.connect(self._on_selection_changed)
        self.markers_check.toggled.connect(self.markers_visible_changed)
        self.retranslate_ui()

    @staticmethod
    def _label(parent: QWidget) -> QLabel:
        label = QLabel(parent)
        label.setWordWrap(True)
        label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        return label

    @staticmethod
    def _set_up_table(table: QTableWidget, rows_shown: int) -> None:
        table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        table.verticalHeader().hide()
        table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        table.horizontalHeader().setStretchLastSection(True)
        header = table.horizontalHeader().height()
        table.setMinimumHeight(header + rows_shown * table.verticalHeader().defaultSectionSize())

    # -- state -------------------------------------------------------------------------

    @property
    def analysis(self) -> FeedingZoneAnalysis | None:
        """The analysis shown, or ``None``."""
        return self._analysis

    @property
    def markers_visible(self) -> bool:
        """Whether the user wants the markers shown in the 3D view."""
        return self.markers_check.isChecked()

    @property
    def selected_zone(self) -> int:
        """The label of the chosen zone, or :data:`NO_ZONE`."""
        rows = self.zone_table.selectionModel().selectedRows()
        if not rows or self._analysis is None:
            return NO_ZONE
        return self._analysis.zones[rows[0].row()].zone

    def set_analysis(self, analysis: FeedingZoneAnalysis | None) -> None:
        """Show ``analysis`` (or clear the panel), with no row chosen."""
        self._analysis = analysis
        self.zone_table.clearSelection()
        self.retranslate_ui()

    def select_zone(self, zone: int) -> None:
        """Choose the row of zone ``zone`` (:data:`NO_ZONE` clears the choice)."""
        if self._analysis is None:
            return
        labels = [entry.zone for entry in self._analysis.zones]
        if zone in labels:
            self.zone_table.selectRow(labels.index(zone))
        else:
            self.zone_table.clearSelection()

    def _on_selection_changed(self) -> None:
        self.zone_selected.emit(self.selected_zone)

    # -- texts -------------------------------------------------------------------------

    def number(self, text: str) -> str:
        """Return the number ``text`` with the decimal separator of the UI language."""
        return localize_number(text, self.decimal_point())

    def _grouped_integer(self, value: int) -> str:
        """Return ``value`` in groups of three digits, as the UI language writes it.

        A comma groups English, a no-break space groups Polish (the language whose decimal
        separator is a comma); the panel knows the language only by its decimal separator.
        """
        separator = "\u00a0" if self.decimal_point() == "," else ","
        return f"{value:,}".replace(",", separator)

    def changeEvent(self, event: QEvent) -> None:
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()
        super().changeEvent(event)

    def retranslate_ui(self) -> None:
        """Set every user-visible string in the current language."""
        self.setWindowTitle(self.tr("Feeding zones"))
        self.method_label.setText(self.method_text())
        self.stored_label.setText(self.stored_text())
        self.markers_check.setText(self.tr("Show &markers in the 3D view"))
        self.markers_check.setToolTip(
            self.tr(
                "A sphere at each hot spot with the radius of the largest inscribed sphere "
                "there; the color tells the zones apart and means nothing else"
            )
        )
        self._fill_headers()
        self._fill_tables()
        self.summary_label.setText(self.summary_text())
        self.necks_label.setText(self.necks_text())
        self.warnings_label.setText(self.warnings_text())
        fit_width_to_body(self.scroll_area)

    def method_text(self) -> str:
        """Return the note on the method: geometric, with what it does not model."""
        return self.tr(
            "Geometric method: hot spots are the local maxima of the distance field, "
            "found from the shape of the casting alone. Overheating at corners is not "
            "modeled, and neither are cores and chills."
        )

    def stored_text(self) -> str:
        """Return the note that the result is not saved in the project."""
        return self.tr(
            "Not stored in the project yet: these results are lost when the analysis "
            "changes or the project is closed."
        )

    def summary_text(self) -> str:
        """Return the number of zones, the prominence threshold and the time."""
        analysis = self._analysis
        if analysis is None:
            return self.tr("No hot spots yet. Use Analysis > Find hot spots.")
        threshold = self.number(length_mm_text(analysis.min_prominence_m))
        seconds = self.number(f"{analysis.total_time_s:.2f}")
        return self.tr(
            "Feeding zones: {count}. Minimum prominence of a hot spot: {threshold} mm. "
            "Computed in {seconds} s."
        ).format(count=len(analysis.zones), threshold=threshold, seconds=seconds)

    def necks_text(self) -> str:
        """Return the heading of the neck table, or a note that there are no necks."""
        analysis = self._analysis
        if analysis is None:
            return ""
        if not analysis.necks:
            return self.tr("Necks: no two zones touch.")
        return self.tr(
            "Necks between touching zones (the neck radius is the highest pass between the "
            "hot spots, in mm):"
        )

    def warnings_text(self) -> str:
        """Return the warnings of the analysis, or a note that there are none."""
        analysis = self._analysis
        if analysis is None:
            return ""
        if not analysis.warnings:
            return self.tr("No warnings.")
        lines = [self.tr("Warnings:")]
        for warning in analysis.warnings:
            text = self.warning_text(warning) if self.warning_text is not None else None
            lines.append(f"• {text or warning.message}")
        return "\n".join(lines)

    def cost_warning_title(self) -> str:
        """Return the title of the question asked before a large step."""
        return self.tr("Find hot spots")

    def cost_warning_text(self, cost: HotSpotCost) -> str:
        """Return the question asked before a large step, from its indicative cost.

        The numbers are measured on one machine and are only a guide
        (:mod:`mrfoundry.app.hot_spot_cost`); the text says so.
        """
        gib = cost.memory_estimate_bytes / _BYTES_PER_GIB
        parts = [
            self.tr("The solid has {count} voxels.").format(
                count=self._grouped_integer(cost.inside_voxels)
            )
        ]
        if cost.time_range_s is not None:
            low_s, high_s = cost.time_range_s
            parts.append(
                self.tr(
                    "Finding hot spots took about {low} to {high} s on the measurement "
                    "computer for grids of this size."
                ).format(low=self.number(f"{low_s:.1f}"), high=self.number(f"{high_s:.1f}"))
            )
        parts.append(
            self.tr(
                "The memory estimate is about {memory} GiB (the highest measured use per "
                "voxel, so it overestimates large models)."
            ).format(memory=self.number(f"{gib:.1f}"))
        )
        if cost.only_block_measured:
            # docs/measurements/hot-spots.md: above 5.0e6 inside voxels only the plain block
            # was measured (up to 1.0e7); the tilted shapes did not fit the 2.0 GB cap.
            parts.append(
                self.tr(
                    "Sizes like this were measured only on a plain block; shapes with many "
                    "maxima need more time and memory."
                )
            )
        elif cost.outside_measured_range:
            parts.append(
                self.tr(
                    "The solid is outside the measured sizes, so these figures are an "
                    "extrapolation."
                )
            )
        parts.append(
            self.tr("The figures come from one computer only and are a rough guide. Continue?")
        )
        return " ".join(parts)

    def _fill_headers(self) -> None:
        zone_headers = [
            (self.tr("Zone"), ""),
            (
                self.tr("Hot spot x; y; z (mm)"),
                self.tr("Position of the hot spot, the point of the largest inscribed sphere"),
            ),
            (
                self.tr("r (mm)"),
                self.tr("Radius of the largest inscribed sphere at the hot spot"),
            ),
            (
                self.tr("Prominence (mm)"),
                self.tr(
                    "How far the distance field falls from the hot spot before it reaches a "
                    "higher one; empty for the highest hot spot of a connected body"
                ),
            ),
            (self.tr("V (cm³)"), self.tr("Voxel volume of the zone")),
            (
                self.tr("M (mm)"),
                self.tr("Modulus of the zone, volume divided by cooling surface"),
            ),
            (
                self.tr("Cooling surface (cm²)"),
                self.tr("Casting surface attributed to the zone"),
            ),
            (
                self.tr("Contact area (cm²)"),
                self.tr("Area of the sections shared with neighboring zones; not cooling surface"),
            ),
            (
                self.tr("k = r/M"),
                self.tr("For comparison only; it does not classify the zone"),
            ),
            (self.tr("Warnings"), self.tr("Number of warnings of the zone, listed below")),
        ]
        self.zone_table.setHorizontalHeaderLabels([text for text, _tip in zone_headers])
        for column, (_text, tip) in enumerate(zone_headers):
            header_item = self.zone_table.horizontalHeaderItem(column)
            if header_item is not None:
                header_item.setToolTip(tip)
        self.neck_table.setHorizontalHeaderLabels(
            [self.tr("Zone A"), self.tr("Zone B"), self.tr("Neck radius (mm)")]
        )

    def _fill_tables(self) -> None:
        analysis = self._analysis
        decimal_point = self.decimal_point()
        zones: tuple[ZoneRow, ...] = ()
        necks: tuple[NeckRow, ...] = ()
        if analysis is not None:
            zones = zone_rows(analysis.zones, decimal_point)
            necks = neck_rows(analysis.necks, decimal_point)
        self.zone_table.setRowCount(len(zones))
        for row, zone_row in enumerate(zones):
            for column, text in enumerate(zone_row.cells()):
                item = QTableWidgetItem(text)
                alignment = Qt.AlignmentFlag.AlignVCenter | (
                    Qt.AlignmentFlag.AlignLeft if column <= 1 else Qt.AlignmentFlag.AlignRight
                )
                item.setTextAlignment(alignment)
                if column == 0:
                    red, green, blue = zone_color_rgb(int(zone_row.zone))
                    item.setData(
                        Qt.ItemDataRole.DecorationRole,
                        QColor.fromRgbF(red, green, blue),
                    )
                self.zone_table.setItem(row, column, item)
        self.neck_table.setRowCount(len(necks))
        for row, neck_row in enumerate(necks):
            for column, text in enumerate(neck_row.cells()):
                item = QTableWidgetItem(text)
                item.setTextAlignment(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight)
                self.neck_table.setItem(row, column, item)
        self.neck_table.setVisible(bool(necks))
