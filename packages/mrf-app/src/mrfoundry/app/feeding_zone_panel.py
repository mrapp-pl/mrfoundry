"""Dock widget with the hot spots and feeding zones of the shown analysis (ADR 0011, proposed).

The panel shows what :func:`mrfoundry.workflow.analyze_hot_spots` found: the zone table, the
necks between touching zones and the warnings, with the notes a reader needs to judge the
numbers (the method is geometric; the result is not stored in the project yet). The numbers
are texts from :mod:`mrfoundry.app.feeding_zone_rows`, so the table and the ``mrf hot-spots``
command show the same digits; this module adds the translated headers and sentences.

The panel holds no 3D data: choosing a row emits :attr:`FeedingZonePanel.zone_selected` and
the window highlights the marker (:mod:`mrfoundry.app.feeding_zone_view`).

Two checks run on demand (:mod:`mrfoundry.app.feeding_zone_extras_job`): the grid convergence
of the hot spots at h and h/2 (ADR 0011, "To verify") and the feeding routes for the riser
zones the user selects in the zone table (ADR 0011, follow-up). There is no default riser
zone: the routes button stays disabled until at least one row is selected. The panel only
asks for them (:attr:`FeedingZonePanel.convergence_requested`,
:attr:`FeedingZonePanel.routes_requested`); the window runs them as background jobs and hands
the results back. They stay in memory like the zones. The verdict of the convergence check
is :attr:`~mrfoundry.analysis.hot_spot_convergence.HotSpotComparison.agrees`, and the
deficits of the routes are shown as values, as :mod:`mrfoundry.analysis.feeding` defines them
(not a pass/fail check); the panel adds no threshold of its own.

With both results the panel also shows how the feeding routes at h and h/2 compare
(:class:`~mrfoundry.analysis.feeding_convergence.FeedingRouteComparison`), which the job of the
second one makes. The verdict, the limits and the numbers are those that ``mrf hot-spots`` prints.
Choosing other riser zones removes the routes and this comparison; the convergence check does not
depend on the risers and stays.

The necks at h and h/2 have a table of their own right below the text of the convergence check, with
every result of the check. A casting can have many necks: the table scrolls by itself, so the
verdict and the warnings above it and the routes below it stay in reach.

The translated sentence of a warning does not say which zone it is about, so the panel puts
the zone or the hot spot in front of it. The link comes from the results, never from the
English message: :attr:`FeedingZone.warnings <mrfoundry.workflow.FeedingZone.warnings>`,
the warnings of the hot spots, pairs, unmatched hot spots and necks of the convergence check, and
:attr:`FeedingRoute.warnings <mrfoundry.analysis.feeding.FeedingRoute.warnings>`. A warning
about the whole casting stands without a name, or with its grid in the convergence check.

The warnings stored with the analysis the zones come from (its import and its grid) are listed
before those of the hot spot step: a gap closed by the grid, for example, joins two zones, and
the hot spot step cannot see it. A line that would repeat an earlier one is left out.

Every user-visible string is set in :meth:`FeedingZonePanel.retranslate_ui`.
"""

from __future__ import annotations

import html
import math
from collections.abc import Callable, Iterable, Sequence
from typing import Protocol

from PySide6.QtCore import QCoreApplication, QEvent, QRect, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QShowEvent
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QDockWidget,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QMainWindow,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from mrfoundry.analysis.body_gaps import KeptApartBody, RiserGap
from mrfoundry.analysis.feeding import (
    FEEDING_RISER_GAP_QUANTITY,
    FeedingAnalysis,
    FeedingRoute,
    deficit_error_mm,
)
from mrfoundry.analysis.feeding_convergence import (
    FeedingRouteComparison,
    RouteChangeCause,
    RouteComparison,
)
from mrfoundry.analysis.hot_spot_convergence import (
    HOT_SPOT_COUNT_CHANGE_QUANTITY,
    HOT_SPOT_POSITION_OFFSET_QUANTITY,
    HOT_SPOT_UNMATCHED_QUANTITY,
    NECK_RADIUS_CHANGE_QUANTITY,
    NECK_UNMATCHED_QUANTITY,
    HotSpotConvergence,
    NeckComparison,
)
from mrfoundry.analysis.hot_spots import (
    HOT_SPOT_UNDECIDED_VOLUME_QUANTITY,
    HOT_SPOT_UNDECIDED_ZONES_QUANTITY,
    MAX_NAMED_ZONES,
    HotSpotAnalysis,
    ZoneConnection,
    max_radius_shortfall_m,
)
from mrfoundry.analysis.modulus import (
    MODULUS_CONTACT_GAPS_QUANTITY,
    MODULUS_CONTACT_GAPS_ZONES_QUANTITY,
    MODULUS_REFERENCE_VOLUME_QUANTITY,
    MODULUS_UNRESOLVED_WALLS_QUANTITY,
    MODULUS_UNRESOLVED_WALLS_ZONES_QUANTITY,
    MODULUS_VOLUME_COUNTED_QUANTITIES,
    MODULUS_VOLUME_DEVIATION_QUANTITY,
    is_volume_sampled,
)
from mrfoundry.analysis.stored_analysis import (
    with_casting_named,
    with_closed_gaps_of_today,
)
from mrfoundry.analysis.zone_block import ZONE_BLOCK_MODULUS_QUANTITY, ZONE_BLOCK_ZONES_QUANTITY
from mrfoundry.analysis.zone_radius import (
    ZONE_ABOVE_RADIUS_QUANTITY,
    ZONES_ABOVE_RADIUS_QUANTITY,
)
from mrfoundry.app.analysis_version_text import (
    OTHER_SIZE_QUANTITY,
    advises_padding,
    measured_to_voxel_centers,
    newer_distance_analysis_warnings,
    old_distance_analysis_warnings,
)
from mrfoundry.app.feeding_zone_rows import (
    MISSING,
    POSITION_SEPARATOR,
    NeckComparisonRow,
    ZoneRow,
    convergence_warnings,
    grids_joining_bodies,
    length_mm_text,
    neck_comparison_rows,
    neck_rows,
    position_mm_texts,
    warning_count_at_h,
    without_old_volume_check,
    without_repeated_wall,
    zone_rows,
)
from mrfoundry.app.field_panel import GAP_DIGITS, format_spacing_mm
from mrfoundry.app.hot_spot_cost import BYTES_PER_GIB, REFINEMENT_VOXEL_FACTOR, HotSpotCost
from mrfoundry.app.hot_spot_markers import zone_color_rgb
from mrfoundry.app.number_text import C_DECIMAL_POINT, localize_number
from mrfoundry.app.shortcuts import without_mnemonic
from mrfoundry.app.side_panel import (
    BodyScrollArea,
    SelectableLabel,
    fit_width_to_body,
    name_after_panel,
)
from mrfoundry.core.limit_text import outside_limit_texts
from mrfoundry.core.units import format_significant, m_to_mm
from mrfoundry.core.validity import RuleWarning
from mrfoundry.mesh.near_bodies import MAX_LISTED_PAIRS, counts_as_contact
from mrfoundry.mesh.surface_attribution import (
    SURFACE_BODIES_QUANTITY,
    SURFACE_BORDER_WIDTH_QUANTITY,
)
from mrfoundry.project import AnalysisRecord, AnalysisWarning
from mrfoundry.workflow import FeedingZoneAnalysis
from mrfoundry.workflow.hot_spots import ZONE_REFERENCE_VOLUME_QUANTITY

__all__ = ["NO_ZONE", "FeedingZonePanel", "analysis_warning", "convergence_voxel_estimate"]

NO_ZONE = 0
"""Value of :attr:`FeedingZonePanel.zone_selected` when no row is chosen (zones start at 1)."""

_PANEL_MIN_WIDTH_PX = 420
_BOTTOM_HEIGHT_DIVISOR = 3
"""Below the 3D view the panel asks for at most the window height divided by this,
without its title bar."""
_ZONE_TABLE_ROWS_SHOWN = 6
_NECK_TABLE_ROWS_SHOWN = 4
_ZONE_COLUMNS = 11
_RADIUS_LARGER_COLUMN = 3
_ZONE_MODULUS_COLUMN = 6
_NECK_COLUMNS = 6
_NECK_COMPARISON_COLUMNS = 8
_NECK_COMPARISON_NUMBER_COLUMNS = range(2, 6)
_ROUTE_COLUMNS = 6
_ROUTE_TABLE_ROWS_SHOWN = 4
_ROUTE_COMPARISON_COLUMNS = 8
_ROUTE_COMPARISON_NUMBER_COLUMNS = range(4, 7)
_ROUTE_ARROW = " → "
_ZONE_LIST_SEPARATOR = ", "
_GRID_H = "h"
_GRID_H_HALF = "h/2"
_FINER_GRID_QUANTITIES = frozenset(
    {
        HOT_SPOT_COUNT_CHANGE_QUANTITY,
        HOT_SPOT_UNMATCHED_QUANTITY,
        HOT_SPOT_POSITION_OFFSET_QUANTITY,
        NECK_RADIUS_CHANGE_QUANTITY,
        NECK_UNMATCHED_QUANTITY,
    }
)
"""The differences between the grids at h and h/2 that the finer grid is advised for, unless a grid
of the check joins separate bodies."""

_ONE_FOR_ALL_QUANTITIES: dict[str | None, str] = {
    HOT_SPOT_UNDECIDED_ZONES_QUANTITY: HOT_SPOT_UNDECIDED_VOLUME_QUANTITY,
    ZONE_BLOCK_ZONES_QUANTITY: ZONE_BLOCK_MODULUS_QUANTITY,
    MODULUS_UNRESOLVED_WALLS_ZONES_QUANTITY: MODULUS_UNRESOLVED_WALLS_QUANTITY,
    ZONES_ABOVE_RADIUS_QUANTITY: ZONE_ABOVE_RADIUS_QUANTITY,
    MODULUS_CONTACT_GAPS_ZONES_QUANTITY: MODULUS_CONTACT_GAPS_QUANTITY,
}
"""The one warning for many zones, and the warning that each of these zones keeps."""

_CASTING_QUANTITIES = frozenset(
    {
        MODULUS_REFERENCE_VOLUME_QUANTITY,
        *MODULUS_VOLUME_COUNTED_QUANTITIES.values(),
        MODULUS_VOLUME_DEVIATION_QUANTITY,
        SURFACE_BODIES_QUANTITY,
        SURFACE_BORDER_WIDTH_QUANTITY,
        ZONE_REFERENCE_VOLUME_QUANTITY,
    }
)
"""Warnings every zone carries although they are about the whole casting
(:mod:`mrfoundry.workflow.hot_spots`), so the panel does not name a zone for them."""


def convergence_voxel_estimate(count_at_h: int) -> int:
    """Indicative count at h/2 (voxels in the metal or cells of the box) from the one at h.

    The count at h times the cube of the refinement factor of the check
    (:data:`~mrfoundry.app.hot_spot_cost.REFINEMENT_VOXEL_FACTOR`, from
    :data:`mrfoundry.analysis.convergence.REFINEMENT_FACTOR`): the grid at h/2 has that
    many cells per cell at h. It is an estimate for the question asked before the step;
    the true count is known only once the grid at h/2 is built.
    """
    return round(count_at_h * REFINEMENT_VOXEL_FACTOR)


def _finite_or_none(value: float | None) -> float | None:
    return value if value is not None and math.isfinite(value) else None


def analysis_warning(warning: RuleWarning) -> AnalysisWarning:
    """The warning ``warning`` of an analysis result in the form the panels translate.

    The same fields as a stored warning (:class:`~mrfoundry.project.AnalysisWarning`); an
    open or non-finite end of the validity range becomes ``None``.
    """
    valid = warning.valid_range
    return AnalysisWarning(
        code=warning.code.value,
        message=warning.message,
        quantity=warning.quantity,
        value=_finite_or_none(warning.value),
        valid_min=_finite_or_none(valid.min) if valid is not None else None,
        valid_max=_finite_or_none(valid.max) if valid is not None else None,
        unit=valid.unit if valid is not None else None,
    )


class _ZoneScrollArea(BodyScrollArea):
    """Scroll area of the panel that asks for limited height below the 3D view.

    The hot spots are marked in the 3D view, so the view must keep the larger part of the
    height; the scroll bar reaches the rest of the panel. The dock layout takes the size hint
    of a dock's content, not of the dock itself, and only when it first gives the panel a
    height. Later it keeps the height the panel has, so a height the user chose stays.
    Beside the view, or floating, the hint is not limited.
    """

    def __init__(self, dock: QDockWidget) -> None:
        super().__init__(dock)
        self._dock = dock

    def sizeHint(self) -> QSize:
        hint = super().sizeHint()
        window = self._dock.parentWidget()
        if (
            self._dock.isFloating()
            or not isinstance(window, QMainWindow)
            or window.dockWidgetArea(self._dock) != Qt.DockWidgetArea.BottomDockWidgetArea
        ):
            return hint
        return QSize(hint.width(), min(hint.height(), window.height() // _BOTTOM_HEIGHT_DIVISOR))

    def scroll_to(self, widgets: Iterable[QWidget]) -> None:
        """Scroll as little as needed to show ``widgets``, or their top when they do not fit.

        ``widgets`` are children of the body; hidden ones are skipped.
        """
        # Texts set just now get their height with the next layout pass, so do it first.
        QCoreApplication.sendPostedEvents(None, QEvent.Type.LayoutRequest.value)
        area = QRect()
        for widget in widgets:
            if not widget.isHidden():
                area = area.united(widget.geometry())
        if area.isEmpty():
            return
        bar = self.verticalScrollBar()
        lowest = area.top()
        highest = area.top() + area.height() - self.viewport().height()
        bar.setValue(min(max(bar.value(), highest), lowest))


class WarningText(Protocol):
    """The text of a warning, as :meth:`mrfoundry.app.field_panel.FieldPanel.warning_message`."""

    def __call__(self, warning: AnalysisWarning, *, cause_known: bool = False) -> str: ...


class FeedingZonePanel(QDockWidget):
    """Dock widget with the zone table, the necks and the warnings of one analysis."""

    zone_selected = Signal(int)
    """The user chose a zone row (its label), or none (:data:`NO_ZONE`).

    With several rows chosen it is the row the user clicked or moved to last."""
    markers_visible_changed = Signal(bool)
    """The user switched the markers in the 3D view on or off."""
    convergence_requested = Signal()
    """The user asked for the convergence check at h/2 of the zones shown."""
    routes_requested = Signal()
    """The user asked for the feeding routes of the selected riser zones
    (:attr:`FeedingZonePanel.selected_zones`)."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("feedingZonePanel")
        self.setAllowedAreas(
            Qt.DockWidgetArea.BottomDockWidgetArea
            | Qt.DockWidgetArea.LeftDockWidgetArea
            | Qt.DockWidgetArea.RightDockWidgetArea
        )
        self._analysis: FeedingZoneAnalysis | None = None
        self._stored_warnings: tuple[AnalysisWarning, ...] = ()
        self._old_field = False
        self._surface_turned = False
        self._other_surface = False
        self._convergence: HotSpotConvergence | None = None
        self._routes: FeedingAnalysis | None = None
        self._route_comparison: FeedingRouteComparison | None = None
        self._busy = False
        self._unseen_result: tuple[QWidget, ...] = ()
        self.warning_text: WarningText | None = None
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
        self.radius_note_label = self._label(body)
        layout.addWidget(self.radius_note_label)
        self.necks_label = self._label(body)
        layout.addWidget(self.necks_label)
        self.neck_table = QTableWidget(0, _NECK_COLUMNS, body)
        self._set_up_table(self.neck_table, _NECK_TABLE_ROWS_SHOWN)
        # A stretched column gets the width that is left, which can cut the note off.
        self.neck_table.horizontalHeader().setStretchLastSection(False)
        layout.addWidget(self.neck_table)
        self.warnings_label = self._label(body)
        layout.addWidget(self.warnings_label)

        self.risers_label = self._label(body)
        layout.addWidget(self.risers_label)
        buttons = QHBoxLayout()
        self.convergence_button = QPushButton(body)
        self.routes_button = QPushButton(body)
        buttons.addWidget(self.convergence_button)
        buttons.addWidget(self.routes_button)
        buttons.addStretch(1)
        layout.addLayout(buttons)
        self.convergence_label = self._label(body)
        layout.addWidget(self.convergence_label)
        self.neck_comparison_label = self._label(body)
        layout.addWidget(self.neck_comparison_label)
        self.neck_comparison_table = QTableWidget(0, _NECK_COMPARISON_COLUMNS, body)
        self._set_up_table(self.neck_comparison_table, _NECK_TABLE_ROWS_SHOWN)
        self.neck_comparison_table.horizontalHeader().setStretchLastSection(False)
        layout.addWidget(self.neck_comparison_table)
        self.routes_label = self._label(body)
        layout.addWidget(self.routes_label)
        self.route_table = QTableWidget(0, _ROUTE_COLUMNS, body)
        self._set_up_table(self.route_table, _ROUTE_TABLE_ROWS_SHOWN)
        layout.addWidget(self.route_table)
        self.routes_warnings_label = self._label(body)
        layout.addWidget(self.routes_warnings_label)
        self.route_comparison_label = self._label(body)
        layout.addWidget(self.route_comparison_label)
        self.route_comparison_table = QTableWidget(0, _ROUTE_COMPARISON_COLUMNS, body)
        self._set_up_table(self.route_comparison_table, _ROUTE_TABLE_ROWS_SHOWN)
        # As in the neck table, the last column is a text that must not be cut off.
        self.route_comparison_table.horizontalHeader().setStretchLastSection(False)
        layout.addWidget(self.route_comparison_table)
        self.route_comparison_warnings_label = self._label(body)
        layout.addWidget(self.route_comparison_warnings_label)
        layout.addStretch(1)
        # As side_panel.set_scrollable_body does, with the scroll area that limits its height.
        self.scroll_area = _ZoneScrollArea(self)
        self.scroll_area.setObjectName(f"{self.objectName()}ScrollArea")
        self.scroll_area.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll_area.setWidgetResizable(True)
        self.scroll_area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll_area.setWidget(body)
        self.setWidget(self.scroll_area)
        name_after_panel(self.scroll_area, self)
        fit_width_to_body(self.scroll_area)

        # Several rows may be chosen: they are the riser zones of the feeding routes.
        self.zone_table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.zone_table.itemSelectionChanged.connect(self._on_selection_changed)
        self.markers_check.toggled.connect(self.markers_visible_changed)
        self.convergence_button.clicked.connect(self.convergence_requested)
        self.routes_button.clicked.connect(self.routes_requested)
        self.retranslate_ui()

    @staticmethod
    def _label(parent: QWidget) -> SelectableLabel:
        label = SelectableLabel(parent)
        label.setWordWrap(True)
        return label

    @staticmethod
    def _set_up_table(table: QTableWidget, rows_shown: int) -> None:
        table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        # Read-only: Tab moves on to the next widget; the arrow keys still move inside.
        table.setTabKeyNavigation(False)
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
        """The label of the first chosen zone, or :data:`NO_ZONE`."""
        zones = self.selected_zones
        return zones[0] if zones else NO_ZONE

    @property
    def selected_zones(self) -> tuple[int, ...]:
        """The labels of the chosen zones in ascending order; empty when none is chosen.

        These are the riser zones of the feeding routes; there is no default.
        """
        if self._analysis is None:
            return ()
        rows = self.zone_table.selectionModel().selectedRows()
        return tuple(sorted(self._analysis.zones[index.row()].zone for index in rows))

    @property
    def convergence(self) -> HotSpotConvergence | None:
        """The convergence check shown, or ``None``."""
        return self._convergence

    @property
    def routes(self) -> FeedingAnalysis | None:
        """The feeding routes shown, or ``None``."""
        return self._routes

    @property
    def route_comparison(self) -> FeedingRouteComparison | None:
        """The comparison of the feeding routes at h and h/2 shown, or ``None``."""
        return self._route_comparison

    def set_analysis(
        self,
        analysis: FeedingZoneAnalysis | None,
        stored_warnings: Iterable[AnalysisWarning] = (),
        record: AnalysisRecord | None = None,
        *,
        surface_turned: bool = False,
    ) -> None:
        """Show ``analysis`` (or clear the panel) from the top, with no row chosen.

        ``stored_warnings`` are those of the distance-field analysis ``analysis`` was
        computed from; they are listed before its own. ``record`` is the stored entry of that
        analysis, or ``None`` when it is not in a project. When its field was
        measured to the voxel centers
        (:func:`~mrfoundry.app.analysis_version_text.measured_to_voxel_centers`), the convergence
        check and the padding advice say what that means for them. ``surface_turned`` says that the
        import turned triangles only after that analysis was stored
        (:func:`~mrfoundry.app.analysis_version_text.surface_turned_since_stored`): the results of
        the convergence check then say not to take them for the zones shown. A volume check of
        an older modulus method is not listed, and its warning about closed gaps has no values
        when a zone counts such gaps as contact.
        With an analysis of another version of the distance analysis, or of the model with other
        triangles or in another size (its warning is among ``stored_warnings``), the distances can
        be measured to another surface, so the panel says that the uncertainty of r is not known.
        The convergence check and the routes of the previous zones are dropped.
        """
        self._analysis = analysis
        modulus = None if record is None else record.modulus
        self._stored_warnings = with_casting_named(
            with_closed_gaps_of_today(
                without_old_volume_check(stored_warnings, modulus),
                record,
                () if analysis is None else (w for z in analysis.zones for w in z.warnings),
            )
        )
        self._old_field = measured_to_voxel_centers(record)
        self._surface_turned = surface_turned
        self._other_surface = (
            surface_turned
            or bool(
                old_distance_analysis_warnings(record) or newer_distance_analysis_warnings(record)
            )
            or any(w.quantity == OTHER_SIZE_QUANTITY for w in self._stored_warnings)
        )
        self._convergence = None
        self._routes = None
        self._route_comparison = None
        self.zone_table.clearSelection()
        self.retranslate_ui()
        # A result of the previous zones may have scrolled the panel down.
        self.scroll_area.verticalScrollBar().setValue(0)

    def set_convergence(
        self,
        convergence: HotSpotConvergence | None,
        route_comparison: FeedingRouteComparison | None = None,
    ) -> None:
        """Show the convergence check of the zones shown (or clear it), scrolled into view.

        ``route_comparison`` compares the routes shown with those at h/2 of this check; without
        it a comparison made from an earlier check is removed.
        """
        self._convergence = convergence
        self._route_comparison = route_comparison
        self.retranslate_ui()
        self._scroll_to_result(
            (
                self.convergence_label,
                self.neck_comparison_label,
                self.neck_comparison_table,
                *self._route_comparison_widgets(),
            )
        )

    def set_routes(
        self,
        routes: FeedingAnalysis | None,
        route_comparison: FeedingRouteComparison | None = None,
    ) -> None:
        """Show the feeding routes of the zones shown (or clear them), scrolled into view.

        ``route_comparison`` compares them with those at h/2 of the convergence check shown;
        without it a comparison of earlier routes is removed.
        """
        self._routes = routes
        self._route_comparison = route_comparison
        self.retranslate_ui()
        self._scroll_to_result(
            (
                self.routes_label,
                self.route_table,
                self.routes_warnings_label,
                *self._route_comparison_widgets(),
            )
        )

    def _route_comparison_widgets(self) -> tuple[QWidget, ...]:
        return (
            self.route_comparison_label,
            self.route_comparison_table,
            self.route_comparison_warnings_label,
        )

    def _scroll_to_result(self, result: tuple[QWidget, ...]) -> None:
        """Scroll to the widgets of a new result; those of a cleared one are hidden.

        A closed panel has no current layout, so it scrolls when it is shown again.
        """
        self._unseen_result = result
        if self.scroll_area.isVisible():
            self._scroll_to_unseen_result()

    def _scroll_to_unseen_result(self) -> None:
        result, self._unseen_result = self._unseen_result, ()
        self.scroll_area.scroll_to(result)

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        if self._unseen_result:
            # The dock gets its size after this event.
            QTimer.singleShot(0, self, self._scroll_to_unseen_result)

    def set_busy(self, busy: bool) -> None:
        """Disable the two checks while a background job runs."""
        self._busy = busy
        self._update_buttons()

    def _update_buttons(self) -> None:
        ready = self._analysis is not None and not self._busy
        self.convergence_button.setEnabled(ready)
        self.routes_button.setEnabled(ready and bool(self.selected_zones))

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
        if self._routes is not None and self._routes.riser_zones != self.selected_zones:
            self._routes = None
            self._route_comparison = None
            self._show_routes()
            fit_width_to_body(self.scroll_area)
        self._update_buttons()
        self.zone_selected.emit(self._highlighted_zone())

    def _highlighted_zone(self) -> int:
        """The zone to highlight in the 3D view: the row last clicked or moved to.

        That is the current row when it is chosen; otherwise (it was just unchosen, or
        the choice was set without a current row) the first chosen zone, or
        :data:`NO_ZONE`.
        """
        row = self.zone_table.currentRow()
        if (
            self._analysis is not None
            and 0 <= row < len(self._analysis.zones)
            and self.zone_table.selectionModel().isRowSelected(row)
        ):
            return self._analysis.zones[row].zone
        return self.selected_zone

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
        title = self.tr("Feeding zones")
        self.setWindowTitle(title)
        # Screen readers name each table after the wording the panel shows near it: the
        # panel title for the zones, the opening words of the neck heading, and the text of
        # the routes button for the routes (named once that text is set, below).
        self.zone_table.setAccessibleName(title)
        self.neck_table.setAccessibleName(self.tr("Necks between touching zones"))
        self.neck_comparison_table.setAccessibleName(self.tr("Necks at h and h/2"))
        self.method_label.setText(self.method_text())
        self.stored_label.setText(self.stored_text())
        self.markers_check.setText(self.tr("Show mar&kers in the 3D view"))
        self.markers_check.setToolTip(
            self.tr(
                "A sphere at each hot spot with the radius of the largest inscribed sphere "
                "there; the color tells the zones apart and means nothing else"
            )
        )
        self.convergence_button.setText(self.tr("Check &convergence (h/2)"))
        self.convergence_button.setToolTip(
            self.tr(
                "Find the hot spots again on a grid with half the voxel spacing and compare "
                "them with these (ADR 0011)"
            )
        )
        self.routes_button.setText(self.tr("Feeding &routes"))
        self.route_table.setAccessibleName(without_mnemonic(self.routes_button.text()))
        self.route_comparison_table.setAccessibleName(self.tr("Feeding routes at h and h/2"))
        self.routes_button.setToolTip(
            self.tr("Feeding routes and the Heuvers check for the selected riser zones")
        )
        self._fill_headers()
        self._fill_tables()
        self.summary_label.setText(self.summary_text())
        radius_note = self.radius_note_text()
        self.radius_note_label.setText(radius_note)
        self.radius_note_label.setVisible(bool(radius_note))
        self.necks_label.setText(self.necks_text())
        self.warnings_label.setText(self.warnings_text())
        shown = self._analysis is not None
        self.risers_label.setText(self.risers_text())
        self.risers_label.setVisible(shown)
        self.convergence_button.setVisible(shown)
        self.routes_button.setVisible(shown)
        self.convergence_label.setText(self.convergence_text())
        self.convergence_label.setVisible(self._convergence is not None)
        self._fill_neck_comparison_table()
        neck_comparison = self.neck_comparison_text()
        self.neck_comparison_label.setText(neck_comparison)
        self.neck_comparison_label.setVisible(bool(neck_comparison))
        self._show_routes()
        self._update_buttons()
        fit_width_to_body(self.scroll_area)

    def _show_routes(self) -> None:
        """Fill or hide the feeding routes and their comparison with those at h/2."""
        self._fill_route_table()
        self.routes_label.setText(self.routes_text())
        self.routes_label.setVisible(self._routes is not None)
        self.routes_warnings_label.setText(self.routes_warnings_text())
        self.routes_warnings_label.setVisible(self._routes is not None)
        compared = self._route_comparison is not None
        self._fill_route_comparison_table()
        self.route_comparison_label.setText(self.route_comparison_text())
        self.route_comparison_label.setVisible(compared)
        self.route_comparison_warnings_label.setText(self.route_comparison_warnings_text())
        self.route_comparison_warnings_label.setVisible(compared)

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
        """Return the number of zones, the prominence threshold, how the volumes were taken and
        the time."""
        analysis = self._analysis
        if analysis is None:
            return self.tr("No hot spots yet. Use Analysis > Find hot spots.")
        threshold = self.number(length_mm_text(analysis.min_prominence_m))
        seconds = self.number(f"{analysis.total_time_s:.2f}")
        if any(map(is_volume_sampled, analysis.moduli)):
            volumes = self.tr(
                "The volumes of the zones are estimated where bodies of the model overlap (see the "
                "warnings)."
            )
        elif analysis.volumes.fallback is None:
            volumes = self.tr("The volumes of the zones are exact.")
        else:
            volumes = self.tr(
                "The volumes of the zones are counted in whole voxels (see the warnings)."
            )
        return self.tr(
            "Feeding zones: {count}. Minimum prominence of a hot spot: {threshold} mm. "
            "{volumes} Computed in {seconds} s."
        ).format(count=len(analysis.zones), threshold=threshold, volumes=volumes, seconds=seconds)

    def _radius_shortfall_m(self) -> float | None:
        """How much larger than r the true radius of a hot spot can be, one limit for all zones;
        ``None`` when it is not known."""
        if self._analysis is None or self._other_surface:
            return None
        return max_radius_shortfall_m(self._analysis.hot_spots.field)

    def radius_note_text(self) -> str:
        """Return why the uncertainty of r is not known; empty when the zone table gives it."""
        if self._analysis is None or not self._analysis.zones:
            return ""
        if max_radius_shortfall_m(self._analysis.hot_spots.field) is None:
            return self.tr(
                "Uncertainty of r not known: the distances were not measured to the surface."
            )
        if self._other_surface:
            return self.tr(
                "Uncertainty of r not known for this analysis: it was stored by another version "
                "of mrFOUNDRY, or with another surface or size of the model."
            )
        return ""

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
        """Return the stored warnings and those of the zones, or a note that there are none."""
        analysis = self._analysis
        if analysis is None:
            return ""
        stored = without_repeated_wall(self._stored_warnings, analysis.warnings)
        subjects = self._zone_subjects(analysis)
        return self._warning_lines(
            [
                *((warning, None) for warning in stored),
                *((w, subjects.get(w)) for w in analysis.warnings),
            ]
        )

    def route_warning_lines(self, result: FeedingAnalysis) -> list[str]:
        """One line for each warning of the feeding routes ``result``, with what it is about."""
        spacing_m = result.analysis.field.grid.spacing_m
        at_risers = [w for w in result.warnings if w.quantity == FEEDING_RISER_GAP_QUANTITY]
        return [
            self._warning_line(
                analysis_warning(warning),
                self._route_subject(result, route),
                self._gaps_text(route, spacing_m)
                or " ".join(
                    filter(
                        None,
                        (
                            self._riser_apart_text(route, spacing_m),
                            self._inversion_text(result, route),
                            self._deficit_error_text(route),
                        ),
                    )
                ),
            )
            + self._contact_text(result, route)
            if route.fed or route.kept_apart is None
            else self._kept_apart_line(route.zone, route.kept_apart, spacing_m)
            + self._contact_text(result, route)
            for route in result.routes
            for warning in route.warnings
        ] + [
            self._warning_line(
                analysis_warning(warning), self._riser_gap_subject(gap, spacing_m), ""
            )
            + self._contact_text(result, gap)
            for gap, warning in zip(result.riser_gaps, at_risers, strict=True)
        ]

    def _warning_lines(self, warnings: Iterable[tuple[AnalysisWarning, str | None]]) -> str:
        """The list of ``warnings``, each with the zone or hot spot it is about (or ``None``).

        The same line is listed once.
        """
        return self._warning_list([self._warning_line(*warning) for warning in warnings])

    def _warning_line(
        self,
        warning: AnalysisWarning,
        subject: str | None,
        note: str = "",
        *,
        cause_known: bool = False,
    ) -> str:
        """One warning with what it is about; ``note`` follows the sentence of the app.

        ``cause_known`` says that ``note`` names the cause, so that sentence does not guess at one.
        """
        text = None
        if self.warning_text is not None:
            text = self.warning_text(warning, cause_known=cause_known)
        # The message of the analysis itself already says what ``note`` says.
        sentence = " ".join(filter(None, (text, note))) if text else warning.message
        return f"• {subject}: {sentence}" if subject else f"• {sentence}"

    def _warning_list(self, lines: list[str]) -> str:
        if not lines:
            return self.tr("No warnings.")
        return "\n".join([self.tr("Warnings:"), *dict.fromkeys(lines)])

    def _zone_subjects(self, analysis: FeedingZoneAnalysis) -> dict[AnalysisWarning, str]:
        """The zone or zones each warning is about; one about the whole casting is left out.

        A warning stored with the analysis is about the whole casting: a casting of one zone has
        the same warning for both, and it is listed once. Of several zones with an equal warning
        the first one is named.
        """
        stored = {warning.message for warning in self._stored_warnings}
        subjects: dict[AnalysisWarning, str] = {}
        for warning in analysis.warnings:
            single = _ONE_FOR_ALL_QUANTITIES.get(warning.quantity)
            if single is not None:
                subjects[warning] = self._several_zones(analysis, single)
        for zone in analysis.zones:
            subject = self.tr("Zone {zone}").format(zone=zone.zone)
            for warning in zone.warnings:
                subjects.setdefault(warning, subject)
        return {
            warning: subject
            for warning, subject in subjects.items()
            if warning.quantity not in _CASTING_QUANTITIES and warning.message not in stored
        }

    def _several_zones(self, analysis: FeedingZoneAnalysis, quantity: str) -> str:
        """The zones that have a warning on ``quantity``, the first ones by their number."""
        zones = [
            zone.zone
            for zone in analysis.zones
            if any(own.quantity == quantity for own in zone.warnings)
        ]
        first = _ZONE_LIST_SEPARATOR.join(str(zone) for zone in zones[:MAX_NAMED_ZONES])
        if len(zones) <= MAX_NAMED_ZONES:
            return self.tr("Several zones ({zones})").format(zones=first)
        return self.tr("Several zones ({zones} and {more} more)").format(
            zones=first, more=len(zones) - MAX_NAMED_ZONES
        )

    def _position(
        self, position_m: tuple[float, float, float], spacing_m: tuple[float, float, float]
    ) -> str:
        return POSITION_SEPARATOR.join(
            position_mm_texts(position_m, spacing_m, self.decimal_point())
        )

    def _convergence_subjects(self, result: HotSpotConvergence) -> dict[int, str]:
        """The hot spot, neck or else grid each warning of the check is about, by its ``id``.

        :attr:`HotSpotConvergence.warnings` lists the warning objects of the hot spots, the
        unmatched hot spots, the pairs and the necks themselves, so the identity tells them
        apart even when two are equal. A hot spot is named with its grid and position, and a
        neck with its zones on both grids: the zone table shows only the zones at h.
        """
        subjects: dict[int, str] = {}
        comparison = result.comparison
        for grid, study, analysis, unmatched in (
            (_GRID_H, result.study.coarse, result.coarse, comparison.unmatched_coarse),
            (_GRID_H_HALF, result.study.fine, result.fine, comparison.unmatched_fine),
        ):
            # Warnings about the whole casting on one grid; those of a hot spot follow.
            for warning in (*study.warnings, *analysis.warnings):
                subjects[id(warning)] = self._grid_subject(warning, analysis, grid)
            spacing_m = analysis.field.grid.spacing_m
            about = [(s.zone, s.position_m, s.warnings) for s in analysis.hot_spots]
            about += [(u.zone, u.position_m, (u.warning,)) for u in unmatched]
            for zone, position_m, warnings in about:
                for warning in warnings:
                    subjects[id(warning)] = self.tr(
                        "Hot spot {zone} at {grid}, position {position} mm"
                    ).format(zone=zone, grid=grid, position=self._position(position_m, spacing_m))
        for match in comparison.matches:
            if match.warning is not None:
                subjects[id(match.warning)] = self.tr(
                    "Hot spot {zone} at h, position {position} mm, matched with hot spot "
                    "{fine_zone} at h/2"
                ).format(
                    zone=match.coarse_zone,
                    position=self._position(
                        match.coarse_position_m, result.coarse.field.grid.spacing_m
                    ),
                    fine_zone=match.fine_zone,
                )
        for neck in comparison.necks:
            if neck.warning is not None:
                subjects[id(neck.warning)] = self._neck_subject(neck)
        return subjects

    def _grid_subject(self, warning: RuleWarning, analysis: HotSpotAnalysis, grid: str) -> str:
        """The grid, or for one warning about many hot spots these and the grid."""
        single = _ONE_FOR_ALL_QUANTITIES.get(warning.quantity)
        if single is None:
            return self.tr("Grid at {grid}").format(grid=grid)
        zones = [
            spot.zone
            for spot in analysis.hot_spots
            if any(own.quantity == single for own in spot.warnings)
        ]
        first = _ZONE_LIST_SEPARATOR.join(str(zone) for zone in zones[:MAX_NAMED_ZONES])
        if len(zones) <= MAX_NAMED_ZONES:
            return self.tr("Hot spots {zones} at {grid}").format(zones=first, grid=grid)
        return self.tr("Hot spots {zones} and {more} more at {grid}").format(
            zones=first, more=len(zones) - MAX_NAMED_ZONES, grid=grid
        )

    def _neck_subject(self, neck: NeckComparison) -> str:
        """The zones of ``neck`` on both grids, first those of the grid its warning starts from.

        That is the grid that has the neck, or h when both grids join the zones. The warning is
        about the widest way between the zones, which can lead through other zones.
        """
        grids = [(_GRID_H, neck.coarse_zones), (_GRID_H_HALF, neck.fine_zones)]
        joined = min(neck.coarse_way_m, neck.fine_way_m) > 0.0
        if neck.coarse_way_m == 0.0:
            grids.reverse()
        if joined and (neck.coarse_way_m, neck.fine_way_m) != (
            neck.coarse_radius_m,
            neck.fine_radius_m,
        ):
            text = self.tr(
                "Narrowest neck on the widest way between zones {a} and {b} at {grid} "
                "(zones {c} and {d} at {other})"
            )
        else:
            text = self.tr(
                "Neck between zones {a} and {b} at {grid} (zones {c} and {d} at {other})"
            )
        (grid, (a, b)), (other, (c, d)) = grids
        return text.format(a=a, b=b, grid=grid, c=c, d=d, other=other)

    def _route_subject(self, result: FeedingAnalysis, route: FeedingRoute) -> str:
        """The zone of ``route`` and, for a fed zone, the neck with the largest deficit, unless
        its route leads across a gap (:meth:`_gaps_text` gives the place then)."""
        if not route.necks:
            return self.tr("Zone {zone}").format(zone=route.zone)
        spacing_m = result.analysis.field.grid.spacing_m
        if route.gaps:
            return self.tr("Zone {zone}").format(zone=route.zone)
        # The first of equal deficits, as in the message of mrfoundry.analysis.feeding.
        worst = max(route.necks, key=lambda neck: neck.deficit_m)
        return self.tr(
            "Zone {zone}, worst neck between zones {far} and {near}, position {position} mm"
        ).format(
            zone=route.zone,
            far=worst.far_zone,
            near=worst.near_zone,
            position=self._position(worst.position_m, spacing_m),
        )

    def _riser_gap_subject(self, gap: RiserGap, spacing_m: tuple[float, float, float]) -> str:
        position = self._position(gap.place_m, spacing_m)
        if len(gap.zones) == 1:
            return self.tr("Riser zone {zone}, position {position} mm").format(
                zone=gap.zones[0], position=position
            )
        return self.tr("Zones {first} and {second}, position {position} mm").format(
            first=gap.zones[0], second=gap.zones[1], position=position
        )

    def risers_text(self) -> str:
        """Return the note on how to choose the riser zones of the feeding routes."""
        return self.tr(
            "Feeding routes: select the zones that carry a riser in the zone table "
            "(Ctrl+click for more than one); there is no default."
        )

    def convergence_text(self) -> str:
        """Return the convergence check at h and h/2: spacings, counts, verdict, warnings."""
        result = self._convergence
        if result is None:
            return ""
        decimal_point = self.decimal_point()
        comparison = result.comparison
        lines = [
            self.tr(
                "Grid convergence of the hot spots (ADR 0011): the hot spots are found again "
                "on a grid with half the voxel spacing and matched with those at h."
            ),
            self.tr(
                "Voxel spacing h: {coarse} mm, h/2: {fine} mm. Hot spots at h: {coarse_count}, "
                "at h/2: {fine_count}. Matched pairs: {matched}. Largest shift of a matched "
                "hot spot: {shift} mm. Largest offset from the position region at h/2: "
                "{offset} mm, limit: {limit} mm."
            ).format(
                coarse=format_spacing_mm(
                    result.coarse.field.grid.spacing_m, decimal_point=decimal_point
                ),
                fine=format_spacing_mm(
                    result.fine.field.grid.spacing_m, decimal_point=decimal_point
                ),
                coarse_count=comparison.coarse_count,
                fine_count=comparison.fine_count,
                matched=len(comparison.matches),
                shift=length_mm_text(comparison.max_shift_m, decimal_point),
                offset=length_mm_text(
                    max((m.offset_m for m in comparison.matches), default=None), decimal_point
                ),
                limit=length_mm_text(
                    max((m.offset_limit_m for m in comparison.matches), default=None),
                    decimal_point,
                ),
            ),
        ]
        if comparison.agrees and result.is_confirmed:
            lines.append(
                self.tr(
                    "Result: every hot spot has a counterpart on the other grid and its "
                    "position converged: the offset is within its limit. The shift can be "
                    "larger than the limit where the geometry does not fix one position, "
                    "for example on the mid-plane of a plate."
                )
            )
        elif comparison.agrees:
            lines.append(
                self.tr(
                    "Result: no difference found, but not confirmed, because the check has "
                    "warnings: a hot spot that neither grid resolves is missing on both. Every hot "
                    "spot has a counterpart on the other grid, with an offset within its limit."
                )
            )
        elif comparison.hot_spots_agree:
            lines.append(self.tr("Result: the necks depend on the grid."))
        else:
            lines.append(self.tr("Result: the hot spots depend on the grid."))
        joining = grids_joining_bodies(result)
        if joining:
            lines.append(self._joined_bodies_text(joining))
        if self._surface_turned:
            lines.append(self._turned_surface_text())
        at_h = warning_count_at_h(result)
        if comparison.agrees and result.is_confirmed and at_h:
            lines.append(self.tr("The grid at h has warnings: {count}.").format(count=at_h))
        if self._old_field:
            lines.append(self._new_fields_text())
        lines.append(self.stored_text())
        subjects = self._convergence_subjects(result)
        advice = "" if joining else self.tr("Use the finer voxel spacing.")
        advised = {id(w) for w in comparison.warnings if w.quantity in _FINER_GRID_QUANTITIES}
        lines.append(
            self._warning_list(
                [
                    self._warning_line(
                        analysis_warning(w), subjects.get(id(w)), advice if id(w) in advised else ""
                    )
                    for w in convergence_warnings(result)
                ]
            )
        )
        return "\n".join(lines)

    def neck_comparison_text(self) -> str:
        """Return the heading of the necks at h and h/2; empty when the check compared none."""
        if self._convergence is None or not self._convergence.comparison.necks:
            return ""
        return self.tr(
            "Necks at h and h/2 (a change within its limit does not show that a radius is "
            "accurate):"
        )

    def _joined_bodies_text(self, grids: tuple[str, ...]) -> str:
        """What the result of the check is about when ``grids`` join separate bodies."""
        if len(grids) > 1:
            return self.tr(
                "Both grids join separate bodies that have a gap between them in the model, so "
                "this result is about the joined shape. Close the gap in CAD or resolve it with "
                "the voxel grid: see the warnings about the bodies."
            )
        return self.tr(
            "The grid at {grid} joins separate bodies that have a gap between them in the model, "
            "so this result is about the joined shape. Close the gap in CAD or resolve it with "
            "the voxel grid: see the warning about the bodies."
        ).format(grid=grids[0])

    def _turned_surface_text(self) -> str:
        """The note on a result of the check when the zones can be those of another shape."""
        return self.tr(
            "The import now turns triangles that face the wrong way, which it did not do when the "
            "analysis was stored, so the check can be about another shape: do not take its result "
            "for the hot spots, necks and feeding routes of the stored analysis."
        )

    def _new_fields_text(self) -> str:
        """The note on the numbers of the check when the zones come from an old field."""
        return self.tr(
            "The check calculates new distance fields with the current version, so its "
            "numbers cannot be compared with those of the stored field."
        )

    def routes_text(self) -> str:
        """Return the note on the feeding routes: risers, method, counts."""
        result = self._routes
        if result is None:
            return ""
        lines = [
            self.tr(
                "Feeding routes for the riser zones {zones} (widest path on the zone graph, "
                "Heuvers check). A riser is assumed at the hot spot of its zone. The deficit "
                "is how much thinner a neck is than the thickest hot spot it has to feed: a "
                "value, not a pass/fail check."
            ).format(zones=_ZONE_LIST_SEPARATOR.join(str(z) for z in result.riser_zones)),
        ]
        if not result.routes:
            lines.append(self.tr("Every zone carries a riser, so there is no route to check."))
        else:
            lines.append(
                self.tr("Zones without a riser: {count}. Unfed zones: {unfed}.").format(
                    count=len(result.routes),
                    unfed=_ZONE_LIST_SEPARATOR.join(str(z) for z in result.unfed_zones) or MISSING,
                )
            )
        lines.append(self.stored_text())
        return "\n".join(lines)

    def routes_warnings_text(self) -> str:
        """Return the warnings of the feeding routes, or a note that there are none."""
        result = self._routes
        if result is None:
            return ""
        text = self._warning_list(self.route_warning_lines(result))
        if self._old_field and advises_padding(result):
            note = self.tr(
                "The deficits come from the old distance field, so the padding of the necks can "
                "be too small."
            )
            return f"{text}\n{note}"
        return text

    def route_comparison_text(self) -> str:
        """Return what the routes at h and h/2 are, the zones on one grid only and the verdict."""
        result = self._route_comparison
        if result is None:
            return ""
        lines = [
            self.tr(
                "Feeding routes at h and h/2 for the riser zones {zones}: the routes are found "
                "again on the grid with half the voxel spacing and compared zone by zone."
            ).format(zones=self._zone_list(result.riser_zones))
        ]
        if result.unmatched_zones:
            lines.append(
                self.tr("Zones at h without a counterpart at h/2: {zones}.").format(
                    zones=self._zone_list(result.unmatched_zones)
                )
            )
        if result.unmatched_fine_zones:
            lines.append(
                self.tr("Zones at h/2 without a counterpart at h: {zones}.").format(
                    zones=self._zone_list(result.unmatched_fine_zones)
                )
            )
        lines.append(self._route_verdict(result))
        if self._surface_turned:
            lines.append(self._turned_surface_text())
        if self._old_field:
            lines.append(self._new_fields_text())
        lines.append(self.stored_text())
        return "\n".join(lines)

    @staticmethod
    def _zone_list(zones: Iterable[int]) -> str:
        return _ZONE_LIST_SEPARATOR.join(str(zone) for zone in zones)

    def _route_verdict(self, result: FeedingRouteComparison) -> str:
        """The verdict in the cases and the order of the ``route result:`` line of the command."""
        changed = [route.coarse.zone for route in result.routes if route.agrees is False]
        if changed:
            return self.tr("Result: the feeding depends on the grid (zones: {zones}).").format(
                zones=self._zone_list(changed)
            )
        if result.not_compared is not None:
            lost = self._lost_riser_zones(result)
            if lost:
                return self.tr(
                    "Result: the routes were not compared, because the hot spots of these riser "
                    "zones have no counterpart at h/2: {zones}."
                ).format(zones=self._zone_list(lost))
            return self.tr(
                "Result: the routes were not compared, because the check finds other hot spots "
                "at h than those shown."
            )
        if result.agrees is None:
            return self.tr(
                "Result: not fully checked. A zone has no counterpart on the other grid, or the "
                "limit for the change of its deficit is not known."
            )
        if not result.routes:
            return self.tr("Result: every zone carries a riser, so there is no route to compare.")
        if self._convergence is not None and not self._convergence.is_confirmed:
            return self.tr(
                "Result: no difference found, but not confirmed, like the hot spots on the two "
                "grids: every zone is fed on both grids or on none, and no largest deficit changes "
                "by more than its limit."
            )
        return self.tr(
            "Result: every zone is fed on both grids or on none, and no largest deficit changes "
            "by more than its limit."
        )

    def _lost_riser_zones(self, result: FeedingRouteComparison) -> list[int]:
        """The riser zones without a counterpart at h/2, when that is why nothing was compared.

        :attr:`FeedingRouteComparison.unmatched_zones` leaves the riser zones out, except when the
        check found other hot spots than those shown, which is the other reason.
        """
        if self._convergence is None:
            return []
        unmatched = {spot.zone for spot in self._convergence.comparison.unmatched_coarse}
        return [
            zone
            for zone in result.riser_zones
            if zone in unmatched and zone not in result.unmatched_zones
        ]

    def route_comparison_warnings_text(self) -> str:
        """Return the warnings of the comparison, or a note that there are none."""
        result = self._route_comparison
        if result is None:
            return ""
        routes = {id(route.warning): route for route in result.routes if route.warning is not None}
        lines = []
        for warning in result.warnings:
            route = routes.get(id(warning))
            if route is None:  # the number of zones that were not checked
                lines.append(self._warning_line(analysis_warning(warning), None))
                continue
            subject = self.tr("Zone {zone}").format(zone=route.coarse.zone)
            cause = self._route_change_text(route)
            note = " ".join(filter(None, (cause, self._passed_hot_spot_text(route))))
            lines.append(
                self._warning_line(
                    analysis_warning(warning), subject, note, cause_known=bool(cause)
                )
            )
        return self._warning_list(lines)

    def _route_change_text(self, route: RouteComparison) -> str:
        """Why the route changed, built from :attr:`RouteComparison.change`; empty without it."""
        change = route.change
        if change is None:
            return ""
        if change.cause is RouteChangeCause.EQUAL_WAYS:
            return self.tr("The route changed because two ways to a riser are nearly equally wide.")
        if change.cause is RouteChangeCause.ONE_GRID_ZONES:
            at_h, at_h_half = self.tr("{zone} only at h"), self.tr("[{zone} at h/2]")
            zones = [
                (at_h if one.grid == _GRID_H else at_h_half).format(zone=one.zone)
                for one in change.zones
            ]
            return self.tr(
                "The route changed because not every zone of the two routes exists on both grids: "
                "{zones}."
            ).format(zones=_ZONE_LIST_SEPARATOR.join(zones))
        contacts = [
            self.tr("{a} and {b} only at {grid}").format(
                a=one.zones[0], b=one.zones[1], grid=one.grid
            )
            for one in change.contacts
        ]
        return self.tr(
            "The route changed because not all neighboring zones of the two routes touch on both "
            "grids: {zones}."
        ).format(zones=_ZONE_LIST_SEPARATOR.join(contacts))

    def _passed_hot_spot_text(self, route: RouteComparison) -> str:
        """The hot spot on the way that the larger deficit comes from; empty when it is that of the
        zone itself. The same cases as ``past hot spot`` in the message of the comparison."""
        if route.deficit_change_m is None or route.same_route:
            return ""
        larger, zones = route.coarse, self._coarse_zone_texts(route)
        if route.deficit_change_m > 0.0:
            larger, zones = route.fine, self._fine_zone_texts(route)
        worst = max(larger.necks, key=lambda neck: neck.deficit_m)
        if worst.far_peak_zone == larger.zone:
            return ""
        return self.tr(
            "The larger deficit comes from hot spot {zone} on the way, so a riser there can be an "
            "alternative."
        ).format(zone=zones[larger.zones.index(worst.far_peak_zone)])

    @staticmethod
    def _coarse_zone_texts(route: RouteComparison) -> list[str]:
        return [str(zone) for zone in route.coarse.zones]

    def _fine_zone_texts(self, route: RouteComparison) -> list[str]:
        """The zones of the route at h/2 by their number at h, or else by that at h/2."""
        return [
            self.tr("[{zone} at h/2]").format(zone=fine) if zone is None else str(zone)
            for zone, fine in zip(route.fine_zones, route.fine.zones, strict=True)
        ]

    def _gaps_text(self, route: FeedingRoute, spacing_m: tuple[float, float, float]) -> str:
        """The gaps between bodies on ``route``, one sentence each; empty without one."""
        sentences = []
        for gap in route.gaps[:MAX_LISTED_PAIRS]:
            text = (
                self.tr("Zone {far} runs across a gap of {gap} mm at {position} mm.")
                if len(gap.zones) == 1
                else self.tr(
                    "The neck between zones {far} and {near} lies in the gap between two bodies. "
                    "The gap is {gap} mm wide, at {position} mm."
                )
            )
            sentences.append(
                text.format(
                    far=gap.zones[0],
                    near=gap.zones[-1],
                    gap=self.number(format_significant(m_to_mm(gap.gap_m), GAP_DIGITS)),
                    position=self._position(gap.place_m, spacing_m),
                )
            )
        if len(route.gaps) > MAX_LISTED_PAIRS:
            more = str(len(route.gaps) - MAX_LISTED_PAIRS)
            sentences.append(self.tr("More gaps on this route: {count}.").format(count=more))
        return " ".join(sentences)

    def _contact_text(self, result: FeedingAnalysis, where: FeedingRoute | RiserGap) -> str:
        """That a gap of a warning counts as contact in the modulus, with a leading space; empty
        when none does. The same cases as in the message of :mod:`mrfoundry.analysis.feeding`."""
        if isinstance(where, RiserGap):
            gaps_m = [where.gap_m]
        elif where.gaps or where.kept_apart is None:
            gaps_m = [gap.gap_m for gap in where.gaps]
        else:
            gaps_m = [where.kept_apart.gap_m]
        width_m = result.contact_gap_m
        if not any(counts_as_contact(gap_m, width_m) for gap_m in gaps_m):
            return ""
        text = self.tr(
            "Where a gap is at most {width} mm wide, the error of the facets of this model, the "
            "modulus takes it for contact: its surface does not count as cooling surface, but no "
            "metal flows across it."
        ).format(width=self.number(format_significant(m_to_mm(width_m), GAP_DIGITS)))
        return f" {text}"

    def _riser_apart_text(self, route: FeedingRoute, spacing_m: tuple[float, float, float]) -> str:
        """The riser that does not touch the casting of a fed zone; empty without one."""
        near = route.kept_apart
        if near is None:
            return ""
        return self.tr(
            "But zone {zone}, which carries a riser, lies behind a gap of {gap} mm at {position} "
            "mm between two separate bodies. If it is meant to feed this casting, do not pad a "
            "neck: merge them in CAD and repeat the analysis."
        ).format(
            zone=near.zone,
            gap=self.number(format_significant(m_to_mm(near.gap_m), GAP_DIGITS)),
            position=self._position(near.place_m, spacing_m),
        )

    def _kept_apart_line(
        self, zone: int, near: KeptApartBody, spacing_m: tuple[float, float, float]
    ) -> str:
        """The warning of an unfed zone next to a body that the grid kept apart from its own. It
        takes the place of the advice to add a riser: one may be drawn already."""
        text = (
            self.tr(
                "This feeding zone is in a part of the casting without a riser, so it is not fed. "
                "Zone {zone}, which carries a riser, lies behind a gap of {gap} mm at {position} "
                "mm between two separate bodies, which the voxel grid keeps apart. If they form "
                "one casting, merge them in CAD and repeat the analysis. If the gap is meant, add "
                "a riser to this zone."
            )
            if near.has_riser
            else self.tr(
                "This feeding zone is in a part of the casting without a riser, so it is not fed. "
                "Zone {zone} lies behind a gap of {gap} mm at {position} mm between two separate "
                "bodies, which the voxel grid keeps apart. If they form one casting, merge them "
                "in CAD and repeat the analysis. If the gap is meant, add a riser to this zone."
            )
        )
        gap = format_significant(m_to_mm(near.gap_m), GAP_DIGITS)
        subject = self.tr("Zone {zone}").format(zone=zone)
        position = self._position(near.place_m, spacing_m)
        text = text.format(zone=near.zone, gap=self.number(gap), position=position)
        return f"• {subject}: {text}"

    def _inversion_text(self, result: FeedingAnalysis, route: FeedingRoute) -> str:
        """That padding the necks alone is not enough when ``route`` has an inversion, or may not
        be when the grid cannot tell; empty without an inversion.

        The same cases and numbers as in the message of :mod:`mrfoundry.analysis.feeding`.
        """
        if route.inversion is not None:
            farther, nearer = route.inversion
            # More than two decimals where these would write the difference as 0.
            excess, _ = outside_limit_texts(
                m_to_mm(route.inversion_m), 0.0, side="above", value_spec=".2f"
            )
            return self.tr(
                "Zone {farther}, farther from the riser, is thicker than zone {nearer} by "
                "{excess} mm, so padding the necks alone is not enough."
            ).format(farther=farther, nearer=nearer, excess=self.number(excess))
        excess = f"{m_to_mm(route.undecided_inversion_m):.2f}"
        if route.undecided_inversion is None or excess == "0.00":
            return ""
        farther, nearer = route.undecided_inversion
        return self.tr(
            "Zone {farther}, farther from the riser, measures {excess} mm thicker than zone "
            "{nearer}, too little for this voxel grid to tell which is thicker (limit {limit} "
            "mm). If it is thicker, padding the necks alone is not enough."
        ).format(
            farther=farther,
            nearer=nearer,
            excess=self.number(excess),
            limit=self.number(f"{m_to_mm(result.inversion_tolerance_m):.2f}"),
        )

    def _deficit_error_text(self, route: FeedingRoute) -> str:
        """How much larger the deficit of ``route`` can be; empty when that is not known."""
        if route.max_deficit_error_m is None:
            return ""
        error = f"{deficit_error_mm(route.max_deficit_error_m):.2f}"
        return self.tr(
            "Because of the voxel grid the deficit on this route can be larger, by at most "
            "{error} mm."
        ).format(error=self.number(error))

    def cost_warning_title(self) -> str:
        """Return the title of the question asked before a large step."""
        return self.tr("Find hot spots")

    def cost_warning_text(self, cost: HotSpotCost) -> str:
        """Return the question asked before a large step, from its indicative cost.

        It starts with the size that caused it: voxels in the metal, cells of the box, or both.
        The numbers are measured on one machine and are only a guide
        (:mod:`mrfoundry.app.hot_spot_cost`); the text says so.
        """
        inside = self._grouped_integer(cost.inside_voxels)
        cells = self._grouped_integer(cost.cells)
        if cost.many_inside_voxels and cost.many_cells:
            size = self.tr(
                "The grid is large: it has {inside} voxels in the metal and {cells} cells in "
                "the box around the solid."
            ).format(inside=inside, cells=cells)
        elif cost.many_cells:
            size = self.tr(
                "The grid is large: the box around the solid has {cells} cells, {inside} of "
                "them in the metal."
            ).format(inside=inside, cells=cells)
        else:
            size = self.tr("The grid is large: it has {inside} voxels in the metal.").format(
                inside=inside
            )
        parts = [size]
        if cost.time_range_s is not None:
            low_s, high_s = cost.time_range_s
            parts.append(
                self.tr(
                    "Finding hot spots took about {low} to {high} s on the measurement "
                    "computer for grids large enough for this question."
                ).format(low=self.number(f"{low_s:.1f}"), high=self.number(f"{high_s:.1f}"))
            )
            parts.append(
                self.tr(
                    "The longest time comes from a shape with very many triangles: a model "
                    "with many triangles takes longer."
                )
            )
        memory = self.tr(
            "The memory estimate is about {memory} GiB, from the cells of the box and the "
            "voxels in the metal."
        )
        return " ".join(parts + self._cost_tail(cost, memory))

    def convergence_cost_title(self) -> str:
        """Return the title of the question asked before a large convergence check."""
        return self.tr("Check convergence (h/2)")

    def convergence_cost_text(self, cost: HotSpotCost) -> str:
        """Return the question asked before a large convergence check.

        ``cost`` is the indicative cost of the whole check
        (:func:`~mrfoundry.app.hot_spot_cost.convergence_check_cost`); its ``inside_voxels``
        and ``cells`` are the counts at h. The time and memory figures were measured for the
        check itself (grids, distance fields and hot spots at h and h/2), not for one step of it.
        The text starts with the size that caused the question, as in :meth:`cost_warning_text`.
        """
        inside = self._grouped_integer(convergence_voxel_estimate(cost.inside_voxels))
        cells = self._grouped_integer(convergence_voxel_estimate(cost.cells))
        factor = self.number(f"{REFINEMENT_VOXEL_FACTOR:g}")
        if cost.many_inside_voxels and cost.many_cells:
            size = self.tr(
                "At h/2 the solid has about {inside} voxels and the box around it about "
                "{cells} cells: {factor} times as many as at h, the cube of the refinement "
                "factor of the check."
            ).format(inside=inside, cells=cells, factor=factor)
        elif cost.many_cells:
            size = self.tr(
                "At h/2 the box around the solid has about {count} cells: {coarse} at h times "
                "{factor}, the cube of the refinement factor of the check."
            ).format(count=cells, coarse=self._grouped_integer(cost.cells), factor=factor)
        else:
            size = self.tr(
                "At h/2 the solid has about {count} voxels: {coarse} at h times {factor}, "
                "the cube of the refinement factor of the check."
            ).format(count=inside, coarse=self._grouped_integer(cost.inside_voxels), factor=factor)
        parts = [size]
        if cost.time_range_s is not None:
            low_s, high_s = cost.time_range_s
            parts.append(
                self.tr(
                    "The whole check took about {low} to {high} s on the measurement computer "
                    "for shapes with few triangles and 1 million voxels or more in the metal "
                    "at h."
                ).format(low=self.number(f"{low_s:.1f}"), high=self.number(f"{high_s:.1f}"))
            )
            parts.append(
                self.tr("A model with many triangles can take longer, even with fewer voxels.")
            )
        memory = self.tr(
            "The memory estimate for the whole check is about {memory} GiB, from the cells of "
            "the box and the voxels in the metal at h."
        )
        return " ".join(parts + self._cost_tail(cost, memory))

    def _cost_tail(self, cost: HotSpotCost, memory_text: str) -> list[str]:
        """The memory estimate (``memory_text``), the notes and the question at the end."""
        gib = cost.memory_estimate_bytes / BYTES_PER_GIB
        parts: list[str] = [memory_text.format(memory=self.number(f"{gib:.1f}"))]
        if cost.only_block_measured:
            # docs/measurements/hot-spots.md, "Box and metal (2026-12-25)": above 1.0e7 voxels in
            # the metal (check: 1.0e6 at h) only the plain block was measured.
            parts.append(
                self.tr(
                    "Sizes like this were measured only on a plain block; shapes with many "
                    "maxima need more time and memory."
                )
            )
        elif cost.outside_measured_range:
            parts.append(
                self.tr(
                    "The grid is outside the measured sizes, so these figures are an extrapolation."
                )
            )
        parts.append(
            self.tr(
                "Each figure comes from one computer only and is a rough guide: a slower computer "
                "takes longer. Continue?"
            )
        )
        return parts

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
                self.tr("Larger by up to (mm)"),
                self.tr(
                    "How much larger than r the true radius can be because of the voxel grid; "
                    "empty when it is not known"
                ),
            ),
            (
                self.tr("Prominence (mm)"),
                self.tr(
                    "How far the distance field falls from the hot spot before it reaches a "
                    "higher one; empty for the highest hot spot of a connected body"
                ),
            ),
            (
                self.tr("V (cm³)"),
                self.tr(
                    "Volume of the zone, exact, estimated in part or counted in whole voxels; the "
                    "summary above the table says which"
                ),
            ),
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
            (
                self.tr("Warnings"),
                self.tr("Number of warnings of the zone; point at it to read them"),
            ),
        ]
        self._set_headers(self.zone_table, zone_headers)
        neck_headers = [
            (self.tr("Zone A"), ""),
            (self.tr("Zone B"), ""),
            (self.tr("Neck radius (mm)"), ""),
            (
                self.tr("Smaller by up to (mm)"),
                self.tr(
                    "How much smaller than the neck radius the true radius can be because of the "
                    "voxel grid"
                ),
            ),
            (
                self.tr("Larger by up to (mm)"),
                self.tr(
                    "How much larger than the neck radius the true radius can be because of the "
                    "voxel grid"
                ),
            ),
            (self.tr("Note"), ""),
        ]
        self._set_headers(self.neck_table, neck_headers)

    @staticmethod
    def _set_headers(table: QTableWidget, headers: list[tuple[str, str]]) -> None:
        """Set the text and the tool tip of every column of ``table``."""
        table.setHorizontalHeaderLabels([text for text, _tip in headers])
        for column, (_text, tip) in enumerate(headers):
            header_item = table.horizontalHeaderItem(column)
            if header_item is not None:
                header_item.setToolTip(tip)

    def _fill_route_table(self) -> None:
        headers = [
            (self.tr("Zone"), self.tr("Zone without a riser")),
            (
                self.tr("Riser zone"),
                self.tr("The riser zone the route ends at; empty for an unfed zone"),
            ),
            (self.tr("Route"), self.tr("The zones from this zone to the riser zone")),
            (
                self.tr("Narrowest neck (mm)"),
                self.tr("Radius of the narrowest neck on the route"),
            ),
            (
                self.tr("Largest deficit (mm)"),
                self.tr(
                    "How much thinner the worst neck of the route is than the thickest hot "
                    "spot it has to feed; the padding it would need"
                ),
            ),
            (
                self.tr("Inversion (mm)"),
                self.tr(
                    "How much thicker a zone farther from the riser is than a zone nearer to "
                    "it; empty when there is none, or when it is too small for the grid to tell"
                ),
            ),
        ]
        self._set_headers(self.route_table, headers)
        routes = self._routes.routes if self._routes is not None else ()
        self.route_table.setRowCount(len(routes))
        for row, route in enumerate(routes):
            for column, text in enumerate(self._route_cells(route)):
                item = QTableWidgetItem(text)
                alignment = Qt.AlignmentFlag.AlignVCenter | (
                    Qt.AlignmentFlag.AlignLeft if column <= 2 else Qt.AlignmentFlag.AlignRight
                )
                item.setTextAlignment(alignment)
                self.route_table.setItem(row, column, item)
        self.route_table.setVisible(bool(routes))

    def _route_cells(self, route: FeedingRoute) -> tuple[str, ...]:
        decimal_point = self.decimal_point()
        if not route.fed:
            return (str(route.zone), MISSING, MISSING, MISSING, MISSING, MISSING)
        return (
            str(route.zone),
            str(route.riser_zone),
            _ROUTE_ARROW.join(str(zone) for zone in route.zones),
            length_mm_text(route.bottleneck_radius_m, decimal_point),
            length_mm_text(route.max_deficit_m, decimal_point),
            length_mm_text(route.inversion_m, decimal_point)
            if route.inversion is not None
            else MISSING,
        )

    def _fill_route_comparison_table(self) -> None:
        headers = [
            (self.tr("Zone"), self.tr("Zone without a riser")),
            (
                self.tr("Zone at h/2"),
                self.tr("The number of the same zone on the grid with half the voxel spacing"),
            ),
            (self.tr("Route at h"), self.tr("The zones from this zone to the riser zone")),
            (
                self.tr("Route at h/2"),
                self.tr("The route on the finer grid, with the zone numbers at h"),
            ),
            (
                self.tr("Deficit at h (mm)"),
                self.tr("The largest deficit of the route at h; empty for an unfed zone"),
            ),
            (
                self.tr("Deficit at h/2 (mm)"),
                self.tr("The largest deficit of the route at h/2; empty for an unfed zone"),
            ),
            (
                self.tr("Limit (mm)"),
                self.tr(
                    "The largest change of the deficit that the grids explain; empty when it is "
                    "not known or the zone is unfed on a grid"
                ),
            ),
            (
                self.tr("Result"),
                self.tr("Whether the two grids agree on the feeding of the zone"),
            ),
        ]
        table = self.route_comparison_table
        self._set_headers(table, headers)
        routes = () if self._route_comparison is None else self._route_comparison.routes
        table.setRowCount(len(routes))
        for row, route in enumerate(routes):
            for column, text in enumerate(self._route_comparison_cells(route)):
                item = QTableWidgetItem(text)
                item.setTextAlignment(
                    Qt.AlignmentFlag.AlignVCenter
                    | (
                        Qt.AlignmentFlag.AlignRight
                        if column in _ROUTE_COMPARISON_NUMBER_COLUMNS
                        else Qt.AlignmentFlag.AlignLeft
                    )
                )
                table.setItem(row, column, item)
        table.setVisible(bool(routes))

    def _route_comparison_cells(self, route: RouteComparison) -> tuple[str, ...]:
        decimal_point = self.decimal_point()
        grids = (
            (route.coarse, self._coarse_zone_texts(route)),
            (route.fine, self._fine_zone_texts(route)),
        )
        verdicts = {
            True: self.tr("agrees"),
            False: self.tr("differs"),
            None: self.tr("not checked"),
        }
        return (
            str(route.coarse.zone),
            str(route.fine.zone),
            *(_ROUTE_ARROW.join(zones) if one.fed else self.tr("unfed") for one, zones in grids),
            *(
                length_mm_text(one.max_deficit_m, decimal_point) if one.fed else MISSING
                for one, _zones in grids
            ),
            length_mm_text(route.limit_m, decimal_point),
            verdicts[route.agrees],
        )

    def _fill_neck_comparison_table(self) -> None:
        way = self.tr(
            "The change is that of the widest way between the zones, which can lead through "
            "other zones; the note then gives it"
        )
        headers = [
            (
                self.tr("Zones at h"),
                self.tr(
                    "The check finds the zones at h again, so for an analysis that another "
                    "version stored the numbers can differ from those of the zone table"
                ),
            ),
            (
                self.tr("Zones at h/2"),
                self.tr("The numbers of the same zones on the grid with half the voxel spacing"),
            ),
            (
                self.tr("Neck radius at h (mm)"),
                self.tr("Empty when the two zones do not touch on this grid"),
            ),
            (
                self.tr("Neck radius at h/2 (mm)"),
                self.tr("Empty when the two zones do not touch on this grid"),
            ),
            (self.tr("Change (mm)"), way),
            (
                self.tr("Limit (mm)"),
                self.tr(
                    "The largest change that the grids explain; empty when it is not known or "
                    "only one grid joins the zones"
                ),
            ),
            (
                self.tr("Result"),
                self.tr("Whether both grids join the zones and the change is within its limit"),
            ),
            (self.tr("Note"), ""),
        ]
        table = self.neck_comparison_table
        self._set_headers(table, headers)
        necks = () if self._convergence is None else self._convergence.comparison.necks
        table.setRowCount(len(necks))
        verdicts = {
            True: self.tr("agrees"),
            False: self.tr("differs"),
            None: self.tr("not checked"),
        }
        rows = neck_comparison_rows(necks, self.decimal_point())
        for row, (neck, texts) in enumerate(zip(necks, rows, strict=True)):
            note = self._neck_comparison_note(neck, texts)
            for column, text in enumerate((*texts.cells(), verdicts[neck.converged], note)):
                item = QTableWidgetItem(text)
                item.setTextAlignment(
                    Qt.AlignmentFlag.AlignVCenter
                    | (
                        Qt.AlignmentFlag.AlignRight
                        if column in _NECK_COMPARISON_NUMBER_COLUMNS
                        else Qt.AlignmentFlag.AlignLeft
                    )
                )
                table.setItem(row, column, item)
        table.setVisible(bool(necks))

    def _neck_comparison_note(self, neck: NeckComparison, texts: NeckComparisonRow) -> str:
        """What the numbers of a compared neck do not say; empty for a neck that both grids have."""
        notes = []
        if texts.way_mm is not None:
            coarse, fine = texts.way_mm
            notes.append(
                self.tr("Widest way between the zones: {coarse} mm at h, {fine} mm at h/2.").format(
                    coarse=coarse, fine=fine
                )
            )
        if min(neck.coarse_way_m, neck.fine_way_m) == 0.0:
            notes.append(self.tr("Joined on one grid only."))
        elif neck.limit_m is None:
            notes.append(self.tr("No limit is known."))
        return " ".join(notes)

    def _neck_cells(self, necks: Sequence[ZoneConnection]) -> list[tuple[str, ...]]:
        """The cells of the neck table: the numbers that ``mrf hot-spots`` prints and a note."""
        decimal_point = self.decimal_point()
        return [
            (
                *row.cells(),
                length_mm_text(neck.neck_radius_uncertainty_m, decimal_point),
                length_mm_text(neck.neck_radius_uncertainty_above_m, decimal_point),
                self._neck_note(neck),
            )
            for neck, row in zip(necks, neck_rows(necks, decimal_point), strict=True)
        ]

    def _neck_note(self, neck: ZoneConnection) -> str:
        """What the grid cannot tell about ``neck``; empty when it shows the connection."""
        if neck.neck_radius_uncertainty_m is None or neck.neck_radius_uncertainty_above_m is None:
            return self.tr("Uncertainty not known: the distances were not measured to the surface")
        if not neck.connection_shown:
            return self.tr("The grid cannot tell whether the zones are connected here")
        return ""

    def _fill_tables(self) -> None:
        analysis = self._analysis
        decimal_point = self.decimal_point()
        zones: tuple[ZoneRow, ...] = ()
        larger = MISSING
        necks: list[tuple[str, ...]] = []
        if analysis is not None:
            spacing_m = analysis.hot_spots.field.grid.spacing_m
            zones = zone_rows(analysis.zones, spacing_m, decimal_point)
            larger = length_mm_text(self._radius_shortfall_m(), decimal_point)
            necks = self._neck_cells(analysis.necks)
        self.zone_table.setRowCount(len(zones))
        for row, zone_row in enumerate(zones):
            zone_cells = list(zone_row.cells())
            zone_cells.insert(_RADIUS_LARGER_COLUMN, larger)
            last = len(zone_cells) - 1
            for column, text in enumerate(zone_cells):
                # A riser sized from this modulus can be too small: the sign stands at the number.
                too_small = (
                    zone_row.riser_modulus_unknown
                    or zone_row.thick_part_modulus_mm is not None
                    or zone_row.riser_modulus_mm is not None
                )
                marked = column == _ZONE_MODULUS_COLUMN and too_small
                item = QTableWidgetItem(f"{text} \u26a0" if marked else text)
                alignment = Qt.AlignmentFlag.AlignVCenter | (
                    Qt.AlignmentFlag.AlignLeft if column <= 1 else Qt.AlignmentFlag.AlignRight
                )
                item.setTextAlignment(alignment)
                if (column == last or marked) and analysis is not None:
                    lines = [self._warning_line(w, None) for w in analysis.zones[row].warnings]
                    if lines:
                        # Rich text, so that Qt wraps the long lines.
                        escaped = "<br>".join(html.escape(line, quote=False) for line in lines)
                        item.setToolTip(f"<qt>{escaped}</qt>")
                        # The same for a screen reader, after the number itself.
                        item.setData(Qt.ItemDataRole.AccessibleDescriptionRole, "\n".join(lines))
                if column == 0:
                    red, green, blue = zone_color_rgb(int(zone_row.zone))
                    item.setData(
                        Qt.ItemDataRole.DecorationRole,
                        QColor.fromRgbF(red, green, blue),
                    )
                self.zone_table.setItem(row, column, item)
        self.neck_table.setRowCount(len(necks))
        for row, cells in enumerate(necks):
            for column, text in enumerate(cells):
                item = QTableWidgetItem(text)
                alignment = Qt.AlignmentFlag.AlignVCenter | (
                    Qt.AlignmentFlag.AlignLeft
                    if column == _NECK_COLUMNS - 1
                    else Qt.AlignmentFlag.AlignRight
                )
                item.setTextAlignment(alignment)
                self.neck_table.setItem(row, column, item)
        self.neck_table.setVisible(bool(necks))
