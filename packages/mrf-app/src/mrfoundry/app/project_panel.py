"""Side panel of the open ``.mrcast`` project: its file and the analyses stored in it.

The file lines also show the mold top, the parting plane and the alloy (``Project.alloy_id``).
Each stored analysis is one row: when it ran (local time, or UTC labeled "UTC" when the
stored time cannot be shown in local time), the voxel spacing (one number,
or its range with the three edges in the tool tip), the thinnest wall in millimeters (an
estimate with its uncertainty, "not determined" when part of the solid is not resolved or separate
bodies nearly touch; see :mod:`mrfoundry.app.wall_text`), the solidification modulus of the
whole casting in millimeters (ADR 0005; an en dash for analyses stored before it was computed, see
:mod:`mrfoundry.app.modulus_text`), and the number of warnings that the Distance field panel
lists for it (issue #2861). A modulus that a new analysis would correct, or that a newer version of
the program stored, has a warning sign (:meth:`ProjectPanel.modulus_notices`). The columns are as
wide as their headers and contents, and the panel as wide as the columns. The values come in meters
from the stored :class:`~mrfoundry.project.AnalysisRecord` and are converted here, for display only
(rule 1).
A click on a row, or Enter on the selected row, asks the window to show that analysis's
stored distance field; the arrow keys only move the selection, so moving through the list reads
no field and opens no message.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from datetime import UTC, datetime
from pathlib import Path

from PySide6.QtCore import QEvent, QLocale, Qt, Signal
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import (
    QAbstractItemView,
    QDockWidget,
    QLabel,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from mrfoundry.app.analysis_version_text import (
    analyzed_in_another_size,
    listed_warnings,
    newer_analysis_version,
    predates_triangle_repair,
)
from mrfoundry.app.field_panel import (
    format_mm,
    format_other_size,
    format_spacing_mm,
    format_spacing_range_mm,
)
from mrfoundry.app.modulus_text import (
    current_modulus_version,
    has_unresolved_walls,
    modulus_texts,
    newer_modulus_version,
    outdated_modulus_version,
)
from mrfoundry.app.number_text import C_DECIMAL_POINT, localize_number
from mrfoundry.app.parting_range import PARTING_HEIGHT_DECIMALS
from mrfoundry.app.side_panel import (
    WrapAnywhereLabel,
    fit_width_to_body,
    set_scrollable_body,
)
from mrfoundry.app.wall_text import (
    PLUS_MINUS,
    format_with_uncertainty_mm,
    wall_not_determined,
)
from mrfoundry.core.units import (
    LENGTH_ZERO_BELOW_M,
    VECTOR_COMPONENT_ZERO_BELOW,
    display_zero,
    format_significant,
    m_to_mm,
)
from mrfoundry.geometry.surface_mesh import ImportWarning
from mrfoundry.project import AnalysisRecord, MoldOrientation, MoldUpAxis, Project
from mrfoundry.workflow import ImportResult

__all__ = [
    "DATE_FORMAT",
    "DATE_TIME_FORMAT",
    "MOLD_TOP_LABELS",
    "UTC_SUFFIX",
    "ProjectPanel",
    "format_analysis_time",
    "mold_top_label",
]

DATE_FORMAT = "%Y-%m-%d %H:%M"
"""Date and time of an analysis in the list (local time; not translated)."""

DATE_TIME_FORMAT = "%Y-%m-%d %H:%M:%S"
"""Date and time of an analysis with seconds, in tool tips and the status bar."""

UTC_SUFFIX = " UTC"
"""Label after a time shown in UTC because it cannot be shown in local time (not translated)."""

MOLD_TOP_LABELS: dict[MoldUpAxis, str] = {
    "+x": "+X",
    "-x": "\N{MINUS SIGN}X",
    "+y": "+Y",
    "-y": "\N{MINUS SIGN}Y",
    "+z": "+Z",
    "-z": "\N{MINUS SIGN}Z",
}
"""Display names of the axis-aligned mold-top directions (axis names; not translated)."""


def format_analysis_time(created_at: datetime, time_format: str) -> str:
    """Return ``created_at`` in local time with ``time_format``; never raise.

    A stored time near the ends of the ``datetime`` range (e.g. ``0001-01-01T00:00:00Z``)
    cannot always be converted to local time: ``astimezone()`` then raises ``OverflowError``.
    Such a time is shown in UTC with :data:`UTC_SUFFIX`, and if even that fails, as the stored
    ISO 8601 text, so that one odd date in a project file cannot break the panel.
    """
    try:
        return created_at.astimezone().strftime(time_format)
    except (OverflowError, ValueError, OSError):
        pass
    try:
        return created_at.astimezone(UTC).strftime(time_format) + UTC_SUFFIX
    except (OverflowError, ValueError, OSError):
        return created_at.isoformat()


def mold_top_label(orientation: MoldOrientation, decimal_point: str = C_DECIMAL_POINT) -> str:
    """Return the display name of a mold-top direction: its axis, or its vector.

    The components of a vector use ``decimal_point`` (the UI language's). A rounding residue
    (``6.1e-17``) and negative zero are shown as ``0``, as in ``mrf info`` and the report.
    """
    axis = orientation.axis
    if axis is not None:
        return MOLD_TOP_LABELS[axis]
    separator = ", " if decimal_point == C_DECIMAL_POINT else "; "  # a comma would be ambiguous
    parts = (
        localize_number(
            format_significant(display_zero(value, VECTOR_COMPONENT_ZERO_BELOW), 3), decimal_point
        )
        for value in orientation.up
    )
    return f"({separator.join(parts)})"


def _parting_height_text(offset_m: float, decimal_point: str) -> str:
    """Return the height of the parting plane in millimeters (no unit), as its panel shows it.

    Rounded to :data:`~mrfoundry.app.parting_range.PARTING_HEIGHT_DECIMALS` by Qt, as the
    spin box of the Parting plane panel is: Python rounds a tie to even, so 2512.125 mm would
    read 2512.12 here and 2512.13 there. Trailing zeros are dropped, and a height that rounds
    to zero has no minus sign.
    """
    height_mm = m_to_mm(display_zero(offset_m, LENGTH_ZERO_BELOW_M))
    locale = QLocale.c()
    locale.setNumberOptions(QLocale.NumberOption.OmitGroupSeparator)
    text = locale.toString(height_mm, "f", PARTING_HEIGHT_DECIMALS)
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return localize_number("0" if text == "-0" else text, decimal_point)


_PANEL_MIN_WIDTH_PX = 360
_COLUMN_COUNT = 5
_SPACING_COLUMN = 1
_MODULUS_COLUMN = 3
_EN_DASH = "\u2013"
_WARNING_SIGN = "⚠"


class _AnalysesList(QTreeWidget):
    """The list of stored analyses: it tells which row the user chose to show.

    :attr:`row_chosen` is emitted for a left click on a row other than the one the window
    shows (:attr:`shown_row`; a click on the shown row changes nothing) and for an activation
    (Enter, a double click). A double click whose first click already chose the row emits
    once, and so does a click in a style that activates on a single click. Moving the
    selection, with the arrow keys or otherwise, emits nothing.
    """

    row_chosen = Signal(int)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.shown_row: Callable[[], int | None] = lambda: None
        """Row of the analysis that the window shows, or ``None`` (set by the panel)."""
        self._choose_on_click = False
        self._in_mouse_event = False
        self._row_chosen_by_last_release: int | None = None
        """The row that the click of the last mouse release chose: a double click that
        follows it on the same row (press, release, press, double click) is that same choice."""
        self.itemClicked.connect(self._on_item_clicked)
        self.itemActivated.connect(self._on_item_activated)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        item = self.itemAt(event.position().toPoint())
        self._choose_on_click = (
            item is not None and self.indexOfTopLevelItem(item) != self.shown_row()
        )
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        self._row_chosen_by_last_release = None
        self._in_mouse_event = True
        try:
            super().mouseReleaseEvent(event)
        finally:
            self._in_mouse_event = False

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:
        self._in_mouse_event = True
        try:
            super().mouseDoubleClickEvent(event)
        finally:
            self._in_mouse_event = False

    def _on_item_clicked(self, item: QTreeWidgetItem, _column: int) -> None:
        if not self._choose_on_click:
            return
        self._choose_on_click = False
        row = self.indexOfTopLevelItem(item)
        self._row_chosen_by_last_release = row
        self.row_chosen.emit(row)

    def _on_item_activated(self, item: QTreeWidgetItem, _column: int) -> None:
        row = self.indexOfTopLevelItem(item)
        if self._in_mouse_event and self._row_chosen_by_last_release == row:
            return  # the click of this double click (or of this release) already chose it
        self.row_chosen.emit(row)


class ProjectPanel(QDockWidget):
    """Dock widget with the project file and the list of its stored analyses.

    Every user-visible string is set in :meth:`retranslate_ui`.
    """

    analysis_selected = Signal(int)
    """The user chose a stored analysis to show: its index in ``Project.analyses``.

    Emitted for a click on a row and for Enter on the selected row, not for every change of
    the selection (the arrow keys only move it).
    """

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("projectPanel")
        self.setAllowedAreas(
            Qt.DockWidgetArea.LeftDockWidgetArea | Qt.DockWidgetArea.RightDockWidgetArea
        )
        self._project: Project | None = None
        self._path: Path | None = None
        self._shown_record: AnalysisRecord | None = None
        self._current_record: AnalysisRecord | None = None
        self._imported: ImportResult | None = None
        self._import_warnings: tuple[ImportWarning, ...] = ()
        self.decimal_point: Callable[[], str] = lambda: C_DECIMAL_POINT
        """Decimal separator of the UI language (set by the window); a dot by default."""

        body = QWidget(self)
        body.setMinimumWidth(_PANEL_MIN_WIDTH_PX)
        layout = QVBoxLayout(body)
        # A project name or alloy id may contain "<": the label never reads it as rich
        # text, and a name without spaces wraps at any character instead of widening the panel.
        self.info_label = WrapAnywhereLabel(body)
        margins = layout.contentsMargins()
        self.info_label.wrap_width_px = _PANEL_MIN_WIDTH_PX - margins.left() - margins.right()
        layout.addWidget(self.info_label)
        self.analyses_label = QLabel(body)
        layout.addWidget(self.analyses_label)
        self.analyses_list = _AnalysesList(body)
        self.analyses_list.shown_row = lambda: self.shown_index
        self.analyses_list.setColumnCount(_COLUMN_COUNT)
        self.analyses_list.setRootIsDecorated(False)
        self.analyses_list.setUniformRowHeights(True)
        self.analyses_list.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.analyses_label.setBuddy(self.analyses_list)
        layout.addWidget(self.analyses_list, 1)
        self.scroll_area = set_scrollable_body(self, body)

        self.analyses_list.row_chosen.connect(self.analysis_selected)
        self.retranslate_ui()

    # -- state -------------------------------------------------------------------------

    def set_project(self, project: Project | None, path: Path | None) -> None:
        """Show ``project`` stored at ``path`` (or nothing) and list its analyses."""
        self._project = project
        self._path = path
        self._fill_list()
        self.retranslate_ui()

    def set_import_warnings(self, import_warnings: Iterable[ImportWarning]) -> None:
        """Count the warnings of the listed analyses as the Distance field panel lists them.

        ``import_warnings`` are those of reading the model of the project now. They tell whether
        the import turns triangles that it did not turn when an older version stored an analysis.
        """
        self._import_warnings = tuple(import_warnings)
        self.retranslate_ui()

    @property
    def selected_index(self) -> int | None:
        """Index of the selected analysis in ``Project.analyses``, or ``None``."""
        items = self.analyses_list.selectedItems()
        if not items:
            return None
        return self.analyses_list.indexOfTopLevelItem(items[0])

    @property
    def shown_index(self) -> int | None:
        """Index of the analysis that the window shows (:meth:`set_shown`), or ``None``.

        It is found again by its entry after :meth:`set_project`, and is ``None`` when the
        listed project no longer has that entry.
        """
        return self._index_of(self._shown_record)

    def _index_of(self, wanted: AnalysisRecord | None) -> int | None:
        if wanted is None or self._project is None:
            return None
        for index, record in enumerate(self._project.analyses):
            if record == wanted:
                return index
        return None

    def set_current_analysis(self, index: int | None, imported: ImportResult | None = None) -> None:
        """Name analysis ``index`` in the notices about an older modulus (``None``: no analysis).

        It is the one of :func:`~mrfoundry.app.workflow_status.current_field_analysis`. Without one
        the notices ask for a new analysis. Like the shown analysis it is found again by its entry
        after :meth:`set_project`. ``imported`` is the model as it is read now: an analysis of this
        file in another size gets a notice
        (:func:`~mrfoundry.app.analysis_version_text.analyzed_in_another_size`).
        """
        analyses = self._project.analyses if self._project is not None else []
        current = None if index is None else analyses[index]
        if current != self._current_record or imported is not self._imported:
            self._current_record = current
            self._imported = imported
            self.retranslate_ui()

    def set_shown(self, index: int | None) -> None:
        """Remember that the window shows analysis ``index`` (``None``: none) and select it.

        A click on the shown row does not ask to show it again; :attr:`analysis_selected`
        is not emitted here.
        """
        analyses = self._project.analyses if self._project is not None else []
        valid = index is not None and 0 <= index < len(analyses)
        self._shown_record = analyses[index] if valid and index is not None else None
        self.select(index, notify=False)

    def select(self, index: int | None, *, notify: bool = True) -> None:
        """Select the analysis ``index`` (``None`` clears the selection).

        With ``notify=True`` :attr:`analysis_selected` is emitted as for a click on the row;
        with ``notify=False`` it is not, for a selection the window already shows.
        """
        if index is None:
            self.analyses_list.clearSelection()
            return
        item = self.analyses_list.topLevelItem(index)
        if item is None:
            return
        self.analyses_list.setCurrentItem(item)
        if notify:
            self.analysis_selected.emit(index)

    def row_texts(self, index: int) -> list[str]:
        """Return the texts of the row of analysis ``index``, one per column."""
        item = self.analyses_list.topLevelItem(index)
        if item is None:
            raise IndexError(f"no analysis {index}")
        return [item.text(column) for column in range(_COLUMN_COUNT)]

    def _fill_list(self) -> None:
        self.analyses_list.blockSignals(True)
        try:
            self.analyses_list.clear()
            analyses = self._project.analyses if self._project is not None else []
            for _record in analyses:
                self.analyses_list.addTopLevelItem(QTreeWidgetItem())
        finally:
            self.analyses_list.blockSignals(False)

    # -- texts -------------------------------------------------------------------------

    def changeEvent(self, event: QEvent) -> None:
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()
        super().changeEvent(event)

    def retranslate_ui(self) -> None:
        """Set every user-visible string in the current language."""
        self.setWindowTitle(self.tr("Project"))
        self.info_label.set_full_text(self.info_text())
        self.analyses_label.setText(self.tr("Stored &analyses:"))
        self.analyses_list.setHeaderLabels(
            [
                self.tr("Date"),
                self.tr("Spacing\n[mm]"),
                self.tr("Thinnest\nwall [mm]"),
                self.tr("Modulus\n[mm]"),
                self.tr("Warnings"),
            ]
        )
        self.analyses_list.setToolTip(
            self.tr("Click an analysis or press Enter to show its stored distance field")
        )
        analyses = self._project.analyses if self._project is not None else []
        for index, record in enumerate(analyses):
            item = self.analyses_list.topLevelItem(index)
            if item is None:
                continue
            for column, text in enumerate(self._row(record)):
                item.setText(column, text)
            item.setToolTip(0, format_analysis_time(record.created_at, DATE_TIME_FORMAT))
            item.setToolTip(
                _SPACING_COLUMN,
                self.tr("Voxel spacing: {spacing} mm").format(
                    spacing=format_spacing_mm(record.spacing_m, decimal_point=self.decimal_point())
                ),
            )
            item.setToolTip(_MODULUS_COLUMN, self.modulus_tool_tip(record))
            # A screen reader gets the meaning of the warning sign at the modulus and also at the
            # date, the only cell of the row that the arrow keys reach.
            notices = "\n".join(self.modulus_notices(record))
            for column in (0, _MODULUS_COLUMN):
                item.setData(column, Qt.ItemDataRole.AccessibleDescriptionRole, notices)
        self._fit_columns()

    def _fit_columns(self) -> None:
        """Size each column to its header and contents, and the list to all columns."""
        tree = self.analyses_list
        header = tree.header()
        width = 2 * tree.frameWidth() + tree.verticalScrollBar().sizeHint().width()
        for column in range(_COLUMN_COUNT):
            tree.resizeColumnToContents(column)
            width += max(tree.sizeHintForColumn(column), header.sectionSizeHint(column))
        tree.setMinimumWidth(width)
        fit_width_to_body(self.scroll_area)

    def number(self, text: str) -> str:
        """Return the number ``text`` with the decimal separator of the UI language."""
        return localize_number(text, self.decimal_point())

    def info_text(self) -> str:
        """Return the project name and file, one item per line."""
        if self._project is None:
            return self.tr("No project is open.")
        lines = [self.tr("Project: {name}").format(name=self._project.name)]
        if self._path is not None:
            lines.append(self.tr("File: {name}").format(name=self._path.name))
        model = self._project.casting_model
        if model is not None:
            orientation = model.mold_orientation
            if orientation is None:
                lines.append(self.tr("Mold top: not set"))
            else:
                lines.append(
                    self.tr("Mold top: {direction}").format(
                        direction=mold_top_label(orientation, self.decimal_point())
                    )
                )
            plane = model.parting_plane
            if plane is None:
                lines.append(self.tr("Parting plane: not set"))
            else:
                lines.append(
                    self.tr("Parting plane: {offset} mm along the mold top").format(
                        offset=_parting_height_text(plane.offset_m, self.decimal_point())
                    )
                )
        alloy_id = self._project.alloy_id
        if alloy_id is None or not alloy_id.strip():
            lines.append(self.tr("Alloy: not set"))
        else:
            lines.append(self.tr("Alloy: {alloy}").format(alloy=alloy_id))
        if not self._project.analyses:
            lines.append(self.tr("No analyses yet. Use Analyze to run one."))
        return "\n".join(lines)

    def wall_cell_text(self, record: AnalysisRecord) -> str:
        """Thinnest wall of a stored analysis for the table, in millimeters (no unit).

        An estimate with its uncertainty, ``38 ± 6``; a given wall, an estimate without a
        stated uncertainty (fewer than four voxels), one stored before the uncertainty
        was recorded, or one whose value or uncertainty is too large for millimeters, as
        the value alone.
        """
        if wall_not_determined(
            record.thinnest_wall_m, record.thinnest_wall_source, record.warnings
        ):
            return self.tr("not determined")
        if record.thinnest_wall_m is None:
            return self.tr("not found")
        uncertainty = record.thinnest_wall_uncertainty_m
        if (
            record.thinnest_wall_source == "estimated"
            and uncertainty is not None
            and uncertainty > 0
        ):
            try:
                value, plus_minus = format_with_uncertainty_mm(record.thinnest_wall_m, uncertainty)
            except ValueError:
                # In practice too large for millimeters (the project accepts any finite
                # length; the uncertainty is positive here): the value alone, as for a
                # given wall, instead of an exception.
                pass
            else:
                return f"{self.number(value)} {PLUS_MINUS} {self.number(plus_minus)}"
        return format_mm(record.thinnest_wall_m, decimal_point=self.decimal_point())

    def modulus_cell_text(self, record: AnalysisRecord) -> str:
        """Solidification modulus of a stored analysis for the table, in millimeters.

        An en dash for an analysis stored before the modulus was computed. A warning sign
        follows a modulus with a notice (:meth:`modulus_notices`).
        """
        if record.modulus is None:
            return _EN_DASH
        texts = modulus_texts(record.modulus)
        if texts.modulus_mm is None:
            return self.tr("undefined")
        number = self.number(texts.modulus_mm)
        if self.modulus_notices(record):
            return f"{number} {_WARNING_SIGN}"
        return number

    def modulus_tool_tip(self, record: AnalysisRecord) -> str:
        """Tool tip of the modulus cell: what the modulus is, its V and A and its notices."""
        if record.modulus is None:
            return self.tr("Not computed: this analysis was stored before the modulus was added")
        texts = modulus_texts(record.modulus)
        tip = self.tr(
            "Solidification modulus of the whole casting, V/A: V = {volume} cm³, A = {area} cm²"
        ).format(volume=self.number(texts.volume_cm3), area=self.number(texts.area_cm2))
        return "\n".join((tip, *self.modulus_notices(record)))

    def modulus_notices(self, record: AnalysisRecord) -> list[str]:
        """What is wrong with the stored modulus, and what to do; empty for a current modulus.

        It counts walls that the voxel grid does not resolve, or it was computed with the model in
        another size, with an older method, or from triangles that the import turns today
        (:func:`~mrfoundry.app.analysis_version_text.predates_triangle_repair`). Except for the
        first, these notices ask for a new analysis, or the last one names the current analysis
        (:meth:`set_current_analysis`). The notice about a method of a newer version of the program
        only asks to update it: the current analysis has a result of an older method.
        """
        if record.modulus is None:
            return []
        notices = []
        instead = self.current_analysis_text()
        size = analyzed_in_another_size(record, self._imported)
        if size is not None:
            advise = not instead and newer_analysis_version(record) is None
            notices.append(
                format_other_size(size, advise=advise, decimal_point=self.decimal_point())
            )
        # One notice asks for a new analysis: the one about the size, when there is one, then the
        # one about the triangles.
        asked = bool(instead) or size is not None
        unturned = predates_triangle_repair(record)
        stored = outdated_modulus_version(record.modulus)
        if stored is not None:
            notices.append(self.outdated_modulus_text(stored, named=asked or unturned))
        newer = newer_modulus_version(record.modulus)
        if newer is not None:
            notices.append(self._newer_modulus_text(newer))
        if unturned:
            notices.append(
                self.tr(
                    "Stored before the program turned triangles that face the wrong way at import; "
                    "the modulus can be wrong."
                )
                if asked
                else self.tr(
                    "Stored before the program turned triangles that face the wrong way at import; "
                    "the modulus can be wrong. Run the analysis again."
                )
            )
        if size is None and has_unresolved_walls(record.warnings):
            notices.insert(
                0,
                self.tr(
                    "Size no riser from this modulus: it counts walls that the voxel grid does not "
                    "resolve, and a thick part beside them freezes later. The feeding zones give a "
                    "modulus for each riser where the grid allows it."
                ),
            )
        if instead and (size is not None or stored is not None or unturned):
            notices.append(instead)
        return notices

    def current_analysis_text(self) -> str:
        """Which analysis to show instead of an older one, or ``""`` without one."""
        index = self._index_of(self._current_record)
        if index is None or self._current_record is None:
            return ""
        date = format_analysis_time(self._current_record.created_at, DATE_FORMAT)
        return self.tr(
            "The analysis in row {row} of the Project panel ({date}) is current: show that one "
            "instead."
        ).format(row=index + 1, date=date)

    def outdated_modulus_text(self, stored_version: str, *, named: bool = False) -> str:
        """The notice for a modulus computed with an older method version.

        It asks for a new analysis unless a current one is ``named`` or another notice asks for it.
        """
        text = (
            self.tr("Computed with an older modulus method (v{stored}, current v{current}).")
            if named
            else self.tr(
                "Computed with an older modulus method (v{stored}, current v{current}); "
                "run the analysis again."
            )
        )
        return text.format(stored=stored_version, current=current_modulus_version())

    def _newer_modulus_text(self, stored_version: str) -> str:
        """The notice for a modulus of a newer version of the program, as in the field panel."""
        return self.tr(
            "Computed with a newer version of mrFOUNDRY (modulus method v{stored}, this program "
            "v{current}). Update mrFOUNDRY."
        ).format(stored=stored_version, current=current_modulus_version())

    def _row(self, record: AnalysisRecord) -> list[str]:
        wall = self.wall_cell_text(record)
        warnings = listed_warnings(
            record.warnings,
            record,
            self._import_warnings,
            analyzed_in_another_size(record, self._imported),
        )
        return [
            format_analysis_time(record.created_at, DATE_FORMAT),
            format_spacing_range_mm(record.spacing_m, decimal_point=self.decimal_point()),
            wall,
            self.modulus_cell_text(record),
            str(len(warnings)),
        ]
