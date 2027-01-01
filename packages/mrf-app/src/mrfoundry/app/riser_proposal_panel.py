"""Dock widget with the risers that the program proposes for the feeding zones.

:class:`RiserProposalPanel` has a field for every value of
:class:`~mrfoundry.workflow.RiserInputs`, a table with the proposed risers and a button that takes
the chosen ones into the panel "Risers". It calculates nothing: the window calls
:func:`mrfoundry.workflow.propose_risers` and :func:`mrfoundry.workflow.place_risers` and gives the
results to :meth:`set_proposals` (:mod:`mrfoundry.app.main_window_riser_proposals`).

**No value has a default, and none is suggested** (rules 2 and 4 in AGENTS.md). What is missing or
wrong is named below its field. The exponent of Chvorinov's rule has fields only while the margin is
one on the solidification time. The values accepted are those that ``mrf propose-risers`` accepts.

The proposals belong to one analysis, one set of inputs and one mold top. The window removes them as
soon as one of the three is another one, and a note says so.

The notes of a riser say where it stands, or why it has no place. Without a mold top no place is
looked for, and a sentence below the table says so.

A riser without a size stays in the table with the reason, but cannot be taken. Neither can one that
is in the panel "Risers" already (:meth:`set_taken`).
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Iterator
from typing import Final

from PySide6.QtCore import QEvent, Qt, QTimer, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QDockWidget,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from mrfoundry.analysis.feeding import FeedingAnalysis
from mrfoundry.app.cli_size_riser import COOLING_FACES
from mrfoundry.app.feeding_zone_panel import NO_ZONE
from mrfoundry.app.feeding_zone_rows import MISSING
from mrfoundry.app.hot_spot_markers import zone_color_rgb
from mrfoundry.app.input_entries import (
    SHOWN_DIGITS,
    Allowed,
    ChoiceEntry,
    Entry,
    NumberEntry,
    SourceEntry,
)
from mrfoundry.app.number_text import C_DECIMAL_POINT, localize_number
from mrfoundry.app.riser_proposal_rows import (
    PlaceRow,
    ProposalRow,
    ProposedPlaces,
    UnfedReason,
    input_warnings,
    proposal_rows,
    quantities_without_source,
    unfed_zones,
    zone_list,
)
from mrfoundry.app.side_panel import SelectableLabel, fit_width_to_body, set_scrollable_body
from mrfoundry.core.units import format_significant
from mrfoundry.core.validity import RuleWarning
from mrfoundry.rules.riser import (
    CHVORINOV_EXPONENT_QUANTITY,
    FEED_EFFICIENCY_QUANTITY,
    HEIGHT_TO_DIAMETER_QUANTITY,
    MODULUS_MARGIN_QUANTITY,
    SHRINKAGE_QUANTITY,
    TIME_MARGIN_QUANTITY,
)
from mrfoundry.workflow import ProposedRiser, RiserInputs, RiserProposals, SourcedValue

__all__ = ["RiserProposalPanel"]

_BASES: Final = ("modulus", "time")
_COLUMNS: Final = 7
_NOTES_COLUMN: Final = 6
_TABLE_ROWS_SHOWN: Final = 8
"""The table is as high as its rows, up to this many of one line; then it scrolls."""
_PANEL_MIN_WIDTH_PX: Final = 420


class RiserProposalPanel(QDockWidget):
    """Dock widget with the inputs of the riser proposals, the proposals and their warnings.

    Every user-visible string is set in :meth:`retranslate_ui` and in the methods it calls.
    """

    inputs_changed = Signal()
    """:meth:`inputs` may give other inputs than before."""
    proposals_requested = Signal()
    """The user asked for the proposals for the present inputs."""
    take_requested = Signal()
    """The user wants the risers of :meth:`chosen_risers` in the panel "Risers"."""
    zone_selected = Signal(int)
    """The user chose the row of a riser on this zone, or no row (``NO_ZONE``)."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("riserProposalPanel")
        self.setAllowedAreas(
            Qt.DockWidgetArea.BottomDockWidgetArea
            | Qt.DockWidgetArea.LeftDockWidgetArea
            | Qt.DockWidgetArea.RightDockWidgetArea
        )
        self._proposals: RiserProposals | None = None
        self._places: ProposedPlaces | None = None
        self._rows: tuple[ProposalRow, ...] = ()
        self._outdated = False
        self._taken: frozenset[int] = frozenset()
        self._other_size: frozenset[int] = frozenset()
        self._can_propose = False
        self._can_take = True
        self._reason = ""
        self.decimal_point: Callable[[], str] = lambda: C_DECIMAL_POINT
        """Decimal separator of the UI language (set by the window); a dot by default."""
        self.route_warning_lines: Callable[[FeedingAnalysis], list[str]] | None = None
        """The translated warnings of the routes (set by the window); English when ``None``."""

        body = QWidget(self)
        body.setMinimumWidth(_PANEL_MIN_WIDTH_PX)
        layout = QVBoxLayout(body)
        self.intro_label = self._label(body)
        layout.addWidget(self.intro_label)
        # In the order of the lines on the screen, which is the order of Tab.
        self.margin = NumberEntry(body)
        self.margin_source = SourceEntry(body)
        self.margin_basis = ChoiceEntry(body, _BASES)
        self.cooling_faces = ChoiceEntry(body, tuple(COOLING_FACES))
        self.ratio = NumberEntry(body)
        self.ratio_source = SourceEntry(body)
        self.exponent = NumberEntry(body)
        self.exponent_source = SourceEntry(body)
        self.efficiency = NumberEntry(body, allowed=Allowed.ABOVE_0_TO_1)
        self.efficiency_source = SourceEntry(body)
        self.shrinkage = NumberEntry(body, allowed=Allowed.NOT_NEGATIVE)
        self.shrinkage_source = SourceEntry(body)
        fields = QGridLayout()
        lines: tuple[tuple[Entry, ...], ...] = (
            (self.margin, self.margin_source, self.margin_basis, self.cooling_faces),
            (self.ratio, self.ratio_source, self.exponent, self.exponent_source),
            (self.efficiency, self.efficiency_source, self.shrinkage, self.shrinkage_source),
        )
        for line, line_entries in enumerate(lines):
            for column, entry in enumerate(line_entries):
                fields.addWidget(entry, line, column)
                fields.setColumnStretch(column, 1)
        self._all_entries = tuple(entry for line_entries in lines for entry in line_entries)
        layout.addLayout(fields)
        self.propose_button = QPushButton(body)
        layout.addLayout(self._left_aligned(self.propose_button))
        self.state_label = self._label(body)
        layout.addWidget(self.state_label)

        self.table = QTableWidget(0, _COLUMNS, body)
        self._set_up_table()
        layout.addWidget(self.table)
        self.take_button = QPushButton(body)
        layout.addLayout(self._left_aligned(self.take_button))
        self.take_note = self._label(body)
        layout.addWidget(self.take_note)
        self.unfed_label = self._label(body)
        layout.addWidget(self.unfed_label)
        self.warnings_label = self._label(body)
        layout.addWidget(self.warnings_label)
        self.distance_label = self._label(body)
        layout.addWidget(self.distance_label)
        layout.addStretch(1)
        self.scroll_area = set_scrollable_body(self, body)

        for entry in self._all_entries:
            entry.changed.connect(self._on_changed)
        self.propose_button.clicked.connect(self.proposals_requested)
        self.take_button.clicked.connect(self.take_requested)
        self.table.itemSelectionChanged.connect(self._on_selection_changed)
        self.visibilityChanged.connect(self._on_visibility_changed)
        self.retranslate_ui()

    @staticmethod
    def _label(parent: QWidget) -> SelectableLabel:
        label = SelectableLabel(parent)
        label.setTextFormat(Qt.TextFormat.PlainText)
        label.setWordWrap(True)
        return label

    @staticmethod
    def _left_aligned(button: QPushButton) -> QHBoxLayout:
        line = QHBoxLayout()
        line.addWidget(button)
        line.addStretch(1)
        return line

    def _set_up_table(self) -> None:
        table, header = self.table, self.table.horizontalHeader()
        table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        # Read-only: Tab moves on to the next widget; the arrow keys still move inside.
        table.setTabKeyNavigation(False)
        table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        table.verticalHeader().hide()
        header.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(_NOTES_COLUMN, QHeaderView.ResizeMode.Stretch)
        # The notes are wrapped, so a row is as high as they need at the width of the column.
        self._height_timer = QTimer(self)
        self._height_timer.setSingleShot(True)
        self._height_timer.setInterval(0)
        self._height_timer.timeout.connect(self._fit_heights)
        header.sectionResized.connect(lambda *_sizes: self._height_timer.start())

    def _fit_heights(self) -> None:
        """Make the rows as high as their notes, and the table as high as its rows, to a limit."""
        table, rows = self.table, self.table.verticalHeader()
        table.resizeRowsToContents()
        limit = _TABLE_ROWS_SHOWN * rows.defaultSectionSize()
        frame = 2 * table.frameWidth()
        table.setFixedHeight(table.horizontalHeader().height() + min(rows.length(), limit) + frame)

    # -- inputs ------------------------------------------------------------------------

    @property
    def entries(self) -> tuple[Entry, ...]:
        """The fields that count now: those of the exponent only with a margin on the time."""
        unused = () if self._needs_exponent else (self.exponent, self.exponent_source)
        return tuple(entry for entry in self._all_entries if entry not in unused)

    @property
    def _needs_exponent(self) -> bool:
        return self.margin_basis.choice == "time"

    def inputs(self) -> RiserInputs | None:
        """The entered values, or ``None`` while one of them is missing or wrong."""
        if any(self._problem(entry) for entry in self.entries):
            return None
        basis, faces = self.margin_basis.choice, self.cooling_faces.choice
        assert basis is not None  # _problem
        assert faces is not None
        top_cools, bottom_cools = COOLING_FACES[faces]
        return RiserInputs(
            margin=_sourced(self.margin, self.margin_source),
            margin_basis="time" if basis == "time" else "modulus",
            chvorinov_exponent=(
                _sourced(self.exponent, self.exponent_source) if self._needs_exponent else None
            ),
            height_to_diameter=_sourced(self.ratio, self.ratio_source),
            top_cools=top_cools,
            bottom_cools=bottom_cools,
            feed_efficiency=_sourced(self.efficiency, self.efficiency_source),
            shrinkage=_sourced(self.shrinkage, self.shrinkage_source),
        )

    def _problem(self, entry: Entry) -> str:
        """What is missing or wrong in ``entry``, or an empty text."""
        if isinstance(entry, SourceEntry):
            wrong = entry.wrong_key
            if wrong is None:
                return ""
            return self.tr("{key} is not a valid source key.").format(key=wrong)
        if isinstance(entry, ChoiceEntry):
            return self.tr("Missing: choose one.") if entry.is_blank else ""
        assert isinstance(entry, NumberEntry)
        if entry.is_blank:
            return self.tr("Missing.")
        value = entry.value
        if value is None:
            return self.tr(
                "Not a number. Type digits with a comma or a dot as the decimal separator, and "
                "no blanks."
            )
        if entry is self.shrinkage and not 0.0 <= value < 1.0:
            return self.tr("Must be a fraction from 0 to below 1.")
        if entry.allowed.holds(value):
            return ""
        if entry.allowed is Allowed.ABOVE_0_TO_1:
            return self.tr("Must be greater than 0 and at most 1.")
        return self.tr("Must be greater than 0.")

    def _reading_note(self, entry: Entry) -> str:
        """What a typed number was read as, if it could have a thousands separator."""
        reading = entry.other_reading if isinstance(entry, NumberEntry) else None
        if reading is None:
            return ""
        value, grouped = reading
        return self.tr(
            "Read as {value}. Type {grouped} without a separator if that is meant."
        ).format(value=localize_number(value, self.decimal_point()), grouped=grouped)

    def _on_changed(self) -> None:
        self._show_messages()
        self.inputs_changed.emit()

    def _show_messages(self) -> None:
        self.exponent.setVisible(self._needs_exponent)
        self.exponent_source.setVisible(self._needs_exponent)
        for entry in self._all_entries:
            problem = self._problem(entry) if entry in self.entries else ""
            entry.set_messages(problem, "" if problem else self._reading_note(entry))

    # -- proposals ---------------------------------------------------------------------

    @property
    def proposals(self) -> RiserProposals | None:
        """The proposals shown, or ``None``."""
        return self._proposals

    @property
    def places(self) -> ProposedPlaces | None:
        """Where the risers of :attr:`proposals` stand, or ``None`` without a mold top."""
        return self._places

    def set_proposals(
        self,
        proposals: RiserProposals | None,
        places: ProposedPlaces | None = None,
        *,
        outdated: bool = False,
    ) -> None:
        """Show ``proposals`` with no row chosen, or remove those shown.

        ``places`` is ``None`` when none were looked for, because there is no mold top.
        ``outdated`` says that proposals were removed, or not shown, because the inputs, the zones,
        the mold top or the model are others now.
        """
        self.table.clearSelection()
        self._proposals, self._places = proposals, places
        self._outdated = outdated
        self._taken = self._other_size = frozenset()
        self._show_proposals()
        if proposals is not None:
            QTimer.singleShot(0, self, self._scroll_to_table)

    def _scroll_to_table(self) -> None:
        self.scroll_area.ensureWidgetVisible(self.table)

    def set_taken(self, zones: Iterable[int], other_size: Iterable[int] = ()) -> None:
        """Say on which zones the proposed riser is in the panel "Risers" already.

        On the zones ``other_size`` a riser with another size was taken before. The proposed one
        can still be taken.
        """
        taken = frozenset(zones)
        other = frozenset(other_size) - taken
        if (taken, other) != (self._taken, self._other_size):
            self._taken, self._other_size = taken, other
            self._show_proposals()

    def set_state(self, *, can_propose: bool, can_take: bool, reason: str) -> None:
        """Enable the two buttons; ``reason`` says why nothing can be proposed now."""
        self._can_propose, self._can_take, self._reason = can_propose, can_take, reason
        self.propose_button.setEnabled(can_propose)
        self.state_label.setText(self.state_text())
        self.state_label.setVisible(bool(self.state_label.text()))
        self._update_take_button()

    def chosen_risers(self) -> tuple[ProposedRiser, ...]:
        """The risers of the chosen rows that have a size and are not in the list yet."""
        if self._proposals is None:
            return ()
        rows = sorted(index.row() for index in self.table.selectionModel().selectedRows())
        chosen = (self._proposals.risers[row] for row in rows)
        return tuple(r for r in chosen if r.riser is not None and r.zone not in self._taken)

    def _update_take_button(self) -> None:
        self.take_button.setEnabled(self._can_take and bool(self.chosen_risers()))

    def _on_selection_changed(self) -> None:
        self._update_take_button()
        rows = sorted(index.row() for index in self.table.selectionModel().selectedRows())
        if not rows or not self._rows:
            self.zone_selected.emit(NO_ZONE)
            return
        # The row clicked or moved to last, as in the zone table.
        current = self.table.currentRow()
        self.zone_selected.emit(self._rows[current if current in rows else rows[0]].zone)

    def _on_visibility_changed(self, visible: bool) -> None:
        """Take the focus from a field behind another tab: no key may change it unseen."""
        focused = self.focusWidget()
        if not visible and focused is not None and not self.isFloating():
            focused.clearFocus()

    def _show_proposals(self) -> None:
        proposals = self._proposals
        self._rows = (
            ()
            if proposals is None
            else proposal_rows(proposals, self.decimal_point(), self._places)
        )
        self.table.setRowCount(len(self._rows))
        for line, row in enumerate(self._rows):
            for column, text in enumerate(self._cells(row)):
                item = QTableWidgetItem(text)
                number = column in (2, 3)
                side = Qt.AlignmentFlag.AlignRight if number else Qt.AlignmentFlag.AlignLeft
                item.setTextAlignment(Qt.AlignmentFlag.AlignVCenter | side)
                if column == 0:  # the color of the marker in the 3D view
                    color = QColor.fromRgbF(*zone_color_rgb(row.zone))
                    item.setData(Qt.ItemDataRole.DecorationRole, color)
                self.table.setItem(line, column, item)
        self._height_timer.start()
        shown = proposals is not None
        self.table.setVisible(shown)
        self.take_button.setVisible(shown)
        for label, text in (
            (self.state_label, self.state_text()),
            (self.take_note, self.take_text()),
            (self.unfed_label, self.unfed_text()),
            (self.warnings_label, self.warnings_text()),
        ):
            label.setText(text)
            label.setVisible(bool(text))
        self._update_take_button()

    # -- texts -------------------------------------------------------------------------

    def _cells(self, row: ProposalRow) -> tuple[str, ...]:
        if row.decided_by == "feed volume":
            decided = self.tr("feed volume")
        else:
            decided = self.tr("modulus of zone {zone}").format(zone=row.sizing_zone)
        notes = [] if row.has_size else [self._no_size_text(row)]
        notes += [self._feed_volume_text(warning) for warning in row.feed_volume_warnings]
        notes += self._no_place_texts(row) if row.place is None else self._place_texts(row.place)
        return (
            str(row.zone),
            row.fed_zones,
            row.diameter_mm or MISSING,
            row.height_mm or MISSING,
            decided if row.has_size else MISSING,
            self._in_list_text(row.zone),
            "\n".join(notes),
        )

    def _in_list_text(self, zone: int) -> str:
        if zone in self._taken:
            return self.tr("yes")
        return self.tr("with another size") if zone in self._other_size else self.tr("no")

    def _no_size_text(self, row: ProposalRow) -> str:
        if row.needed_diameter_mm is None or row.largest_diameter_mm is None:
            return self.tr(
                "No size: with any diameter, a base that lies on zone {zone} as a whole takes so "
                "much of its cooling surface that the riser does not keep the margin over it."
            ).format(zone=row.zone)
        if row.decided_by == "feed volume":
            text = self.tr(
                "No size: the feed volume asks for a diameter of {needed} mm, but above {largest} "
                "mm a base that lies on zone {zone} as a whole takes so much of its cooling "
                "surface that the riser does not keep the margin over it."
            )
        else:
            text = self.tr(
                "No size: another zone asks for a diameter of {needed} mm, but above {largest} mm "
                "a base that lies on zone {zone} as a whole takes so much of its cooling surface "
                "that the riser does not keep the margin over it."
            )
        return text.format(
            needed=row.needed_diameter_mm, largest=row.largest_diameter_mm, zone=row.zone
        )

    def _place_texts(self, place: PlaceRow) -> list[str]:
        """Where a riser stands, and what the user has to know about that place."""
        if place.is_below:
            text = self.tr("Place: {beside} mm beside and {height} mm below the hot spot.")
        else:
            text = self.tr("Place: {beside} mm beside and {height} mm above the hot spot.")
        texts = [text.format(beside=place.beside_mm, height=place.height_mm)]
        if place.overlaps:
            texts.append(
                self.tr(
                    "At these places it overlaps the riser on zone {zones}: move one of them if "
                    "you take both."
                ).format(zones=place.overlaps)
            )
        if place.ends_below_top:
            texts.append(
                self.tr(
                    "It ends below the highest point of the casting, but an open riser reaches the "
                    "top of the mold: make it higher, or choose a blind one."
                )
            )
        return texts

    def _no_place_texts(self, row: ProposalRow) -> list[str]:
        """Why a riser with a size has no place; nothing without a mold top."""
        if row.no_place is None or row.no_place.reason == "no size":
            return []
        if row.no_place.reason == "on a neck":
            return [self.tr("No place: the riser stands on a neck, whose size is not known.")]
        if row.no_place.reason == "no flat face" or row.largest_base_mm is None:
            return [
                self.tr(
                    "No place: zone {zone} has no flat face that points to the mold top with free "
                    "space above it."
                ).format(zone=row.zone)
            ]
        return [
            self.tr(
                "No place: the base is too wide for the flat faces of zone {zone} that point to "
                "the mold top; the largest that fits has a diameter of {largest} mm."
            ).format(zone=row.zone, largest=row.largest_base_mm)
        ]

    def _feed_volume_text(self, warning: RuleWarning) -> str:
        inputs = self.inputs()
        if inputs is None or inputs.feed_efficiency.value > inputs.shrinkage.value:
            return warning.message
        return self.tr(
            "The riser holds too little metal for the shrinkage: with a feed efficiency that is "
            "not above the shrinkage, no riser volume is enough."
        )

    def state_text(self) -> str:
        """What the user has to do before the proposals, or why they are gone."""
        lines = []
        if self._outdated and self._proposals is None:
            lines.append(
                self.tr(
                    "The proposals were removed: an input, the zones, the analysis, the mold top "
                    "or the model has changed since. Propose the risers again."
                )
            )
        if self._reason:
            lines.append(self._reason)
        return "\n".join(lines)

    def take_text(self) -> str:
        """What happens with a riser that is taken into the list."""
        if self._proposals is None:
            return ""
        if self._places is None:
            return " ".join(
                (
                    self.tr(
                        "Choose the rows of the risers you want (Ctrl+click for more than one). A "
                        "riser gets its diameter and height in the panel Risers; its kind, its "
                        "neck and its place on the casting are yours to enter there."
                    ),
                    self.tr(
                        "The program can also find the places, but it needs the mold top for that: "
                        "choose it in the menu Orientation, which needs a project, and propose the "
                        "risers again."
                    ),
                )
            )
        return self.tr(
            "Choose the rows of the risers you want (Ctrl+click for more than one). A riser gets "
            "its diameter and height in the panel Risers, and its base point and axis if it has a "
            "place; its kind and its neck are yours to enter there."
        )

    def unfed_text(self) -> str:
        """The zones that no riser feeds, each with the reason."""
        if self._proposals is None:
            return ""
        unfed = unfed_zones(self._proposals)
        if not unfed:
            return self.tr("Zones without feed: none.")
        reasons = {
            UnfedReason.TOO_COARSE_GRID: self.too_coarse_grid_text(),
            UnfedReason.NO_MODULUS: self.tr("the zone has no modulus, so no riser can be sized"),
        }
        zones = zone_list(tuple(zone.zone for zone in unfed))
        heading = self.tr("Zones without feed: {zones}. No riser is sized for them.")
        return "\n".join(
            [
                heading.format(zones=zones),
                *(
                    "• "
                    + self.tr("Zone {zone}: {reason}.").format(
                        zone=zone.zone, reason=reasons[zone.reason]
                    )
                    for zone in unfed
                ),
            ]
        )

    def too_coarse_grid_text(self) -> str:
        """:data:`~mrfoundry.workflow.TOO_COARSE_GRID_REASON` in the UI language."""
        return self.tr(
            "the voxel grid is too coarse for the thin walls of the casting and gives no modulus "
            "for a riser; analyze again with a finer voxel spacing, if the cell limit allows one, "
            "or without a spacing, so that the program chooses it from the thinnest wall"
        )

    def distance_text(self) -> str:
        """:data:`~mrfoundry.workflow.FEEDING_DISTANCE_NOTE` in the UI language."""
        return self.tr(
            "Note: the feeding distance is not checked, because the program has no data with a "
            "source for it: a zone that is listed as fed can be too far from its riser"
        )

    def warnings_text(self) -> str:
        """The warnings that are not about one riser: of the inputs and of the routes."""
        proposals = self._proposals
        if proposals is None:
            return ""
        lines = [self._input_warning_text(warning) for warning in input_warnings(proposals)]
        without_source = quantities_without_source(proposals)
        if without_source:
            names = self._quantity_names()
            lines.append(
                self.tr(
                    "Given without a source, so the sizes have low confidence: {values}."
                ).format(values=", ".join(names.get(name, name) for name in without_source))
            )
        lines = [f"• {line}" for line in lines]
        if self.route_warning_lines is None:
            lines += [f"• {warning.message}" for warning in proposals.routes.warnings]
        else:
            lines += self.route_warning_lines(proposals.routes)
        if not lines:
            return self.tr("No warnings about the inputs and the feeding routes.")
        return "\n".join([self.tr("Warnings:"), *dict.fromkeys(lines)])

    def _input_warning_text(self, warning: RuleWarning) -> str:
        if (
            warning.quantity not in (MODULUS_MARGIN_QUANTITY, TIME_MARGIN_QUANTITY)
            or warning.value is None
        ):
            return warning.message
        value = localize_number(
            format_significant(warning.value, SHOWN_DIGITS), self.decimal_point()
        )
        return self.tr(
            "The margin of {value} is below 1: the riser solidifies before the zone it should feed."
        ).format(value=value)

    def _quantity_names(self) -> dict[str, str]:
        margin = self.tr("margin")
        return {
            MODULUS_MARGIN_QUANTITY: margin,
            TIME_MARGIN_QUANTITY: margin,
            CHVORINOV_EXPONENT_QUANTITY: self.tr("Chvorinov exponent"),
            HEIGHT_TO_DIAMETER_QUANTITY: self.tr("height-to-diameter ratio"),
            FEED_EFFICIENCY_QUANTITY: self.tr("feed efficiency"),
            SHRINKAGE_QUANTITY: self.tr("shrinkage"),
        }

    def changeEvent(self, event: QEvent) -> None:
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()
        super().changeEvent(event)

    def _sourced_labels(self) -> Iterator[tuple[NumberEntry, SourceEntry, str]]:
        yield self.margin, self.margin_source, self.tr("Margin of the riser over the zone")
        yield self.exponent, self.exponent_source, self.tr("Exponent of Chvorinov's rule")
        yield self.ratio, self.ratio_source, self.tr("Height of the riser over its diameter")
        yield (
            self.efficiency,
            self.efficiency_source,
            self.tr("Feed efficiency (fraction above 0, at most 1)"),
        )
        yield (
            self.shrinkage,
            self.shrinkage_source,
            self.tr("Volumetric shrinkage (fraction from 0 to below 1)"),
        )

    def retranslate_ui(self) -> None:
        """Set every user-visible string in the current language."""
        self.setWindowTitle(self.tr("Riser proposals"))
        self.intro_label.setText(
            self.tr(
                "Cylindrical risers by the modulus method for the zones of the panel Feeding "
                "zones. No value has a default: enter those of your alloy, riser type and foundry "
                "practice. A value without a source key is accepted with a warning. Neither the "
                "values nor the proposals are stored in the project."
            )
        )
        for number, source, text in self._sourced_labels():
            number.set_label(text)
            source.set_label(self.tr("Source keys, separated by commas"), of=text)
        not_chosen = self.tr("(not chosen)")
        bases = {"modulus": self.tr("the modulus"), "time": self.tr("the solidification time")}
        faces = {
            "none": self.tr("none"),
            "top": self.tr("top"),
            "bottom": self.tr("bottom"),
            "both": self.tr("top and bottom"),
        }
        self.margin_basis.set_label(self.tr("The margin multiplies"))
        self.margin_basis.set_texts(not_chosen, bases.__getitem__)
        self.cooling_faces.set_label(self.tr("Cooling end faces of the riser"))
        self.cooling_faces.set_texts(not_chosen, faces.__getitem__)
        for entry in self._all_entries:
            if isinstance(entry, NumberEntry):
                entry.show_decimal_point(self.decimal_point())
        self.propose_button.setText(self.tr("Propose risers"))
        self.take_button.setText(self.tr("Take into the list"))
        self.table.setAccessibleName(self.windowTitle())
        self.table.setHorizontalHeaderLabels(
            [
                self.tr("Zone"),
                self.tr("Feeds zones"),
                self.tr("Diameter (mm)"),
                self.tr("Height (mm)"),
                self.tr("Size decided by"),
                self.tr("In the list"),
                self.tr("Notes"),
            ]
        )
        self.distance_label.setText(f"{self.distance_text()}.")
        self._show_messages()
        self._show_proposals()
        fit_width_to_body(self.scroll_area)


def _sourced(number: NumberEntry, source: SourceEntry) -> SourcedValue:
    value = number.value
    assert value is not None  # RiserProposalPanel._problem
    return SourcedValue(value, source.keys)
