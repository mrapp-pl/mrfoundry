"""Dock widget with the parts of a gating system: sprue, runner, ingates and filter.

:class:`GatingPartsPanel` lets the engineer enter the parts, one
:class:`~mrfoundry.app.gating_part_form.PartForm` for each, and opens and saves them as the JSON
file of :mod:`mrfoundry.app.gating_parts_file`. There is one sprue, one runner and one filter at
most, and any number of ingates. Lengths are entered in mm and angles in degrees.

No size has a default and none is proposed: a new part has empty fields, and what is missing is
named. Only its direction starts as the mold top of the project, if there is one, and a note says so
as long as the direction is still that one.

What others take from here
--------------------------

:meth:`GatingPartsPanel.shapes` gives the shapes of the complete parts for the 3D view, by name, and
:meth:`GatingPartsPanel.parts` their records; :attr:`GatingPartsPanel.parts_changed` says when they
became others. The panel draws nothing. A part so far from the casting that the 3D view could not
show both is not among the shapes, and its row says so.

Placing with the mouse
----------------------

Every part has a button that asks to place it in the 3D view
(:attr:`GatingPartsPanel.placing_requested`). The window starts the pick mode and says so with
:meth:`GatingPartsPanel.set_placing_state`. The points come back through
:meth:`GatingPartsPanel.set_point` and :meth:`GatingPartsPanel.set_level_of`, which fill in the
fields as if they were typed; a size is never filled in. :attr:`GatingPartsPanel.marks` are the
points to mark in the view and :attr:`GatingPartsPanel.placed_part` is what a click needs to know.

Areas
-----

Beside the sizes of the sprue, the runner and each ingate stands the area of the entered sizes. If
the window has a current gating calculation (:meth:`GatingPartsPanel.set_calculation`), the area
that the panel "Gating calculation" shows stands below it, with the difference. An ingate has the
number of the ingate in the calculation. The panel gives no verdict and changes no size.

Saving
------

Only complete parts are saved, so that no file lacks a part that the panel shows. As the panel
"Risers", this one asks before it replaces what another program changed in its file, and never
writes to a project.
"""

from __future__ import annotations

import itertools
import logging
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Final

import numpy as np
from numpy.typing import NDArray
from PySide6.QtCore import QCoreApplication, QEvent, Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QDockWidget,
    QFileDialog,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from mrfoundry.app.error_texts import describe_error, plain_box_text
from mrfoundry.app.file_suffix import file_suffix
from mrfoundry.app.gating_part_form import COMPONENTS, PartForm, point_number
from mrfoundry.app.gating_part_geometry import SAME_POINT_M, PartError, PartProblem, PartShape
from mrfoundry.app.gating_part_record import (
    FilterPart,
    GatingPart,
    GatingParts,
    IngatePart,
    PartKind,
    RunnerPart,
    SpruePart,
    Vector3,
)
from mrfoundry.app.gating_parts_file import (
    GatingPartsFileError,
    gating_parts_file_text,
    read_gating_parts_file,
    write_gating_parts_file,
)
from mrfoundry.app.gating_rows import GatingCell, GatingQuantity, gating_rows
from mrfoundry.app.input_entries import Entry, NumberEntry, in_layout_order
from mrfoundry.app.input_file_replacement import (
    Replace,
    Unreadable,
    is_same_file,
    leads_to_project_name,
    present_bytes,
    project_error,
)
from mrfoundry.app.number_text import C_DECIMAL_POINT, localize_number
from mrfoundry.app.path_checks import path_exists
from mrfoundry.app.project_panel import mold_top_label
from mrfoundry.app.riser_panel import _breakable, _Line
from mrfoundry.app.side_panel import (
    SelectableLabel,
    WrapAnywhereLabel,
    fit_width_to_body,
    set_scrollable_body,
)
from mrfoundry.core.units import format_significant, m2_to_cm2, m_to_mm
from mrfoundry.geometry import SurfaceMesh
from mrfoundry.project import MoldOrientation
from mrfoundry.workflow import GatingCalculation

__all__ = [
    "FARTHEST_DIAGONALS",
    "NEXT_POINT",
    "CalculationState",
    "GatingPartsPanel",
    "PartMark",
    "PlacedPart",
]

_log = logging.getLogger(__name__)

_PANEL_MIN_WIDTH_PX = 320
_WRAP_WIDTH_PX = 260
"""A word wider than this, such as a file name, breaks at any character."""
_FILE_SUFFIX = ".json"
_AREA_DIGITS: Final = 4
"""Significant digits of an area, as in the panel "Gating calculation"."""
FARTHEST_DIAGONALS: Final = 20.0
"""A part that reaches farther than this from the center of the casting, in diagonals of the
casting, is not drawn. With a much larger scene the near plane of the camera, which VTK keeps at
0.001 of the far one, would cut the casting off. A limit of the drawing, not of a gating system."""
NEXT_POINT: Final = "points_m"
"""For :meth:`GatingPartsPanel.set_point`: the first point of the runner that is not set yet."""


@dataclass(frozen=True)
class CalculationState:
    """What the window knows about the gating calculation.

    Attributes:
        current: The calculation that belongs to the inputs, the model and the mold top of the
            moment, or ``None``.
        outdated: Without a current one: whether there was one before something changed.
        areas_entered: Whether the ingate areas of ``current`` were entered in its inputs.
    """

    current: GatingCalculation | None = None
    outdated: bool = False
    areas_entered: bool = False


@dataclass(frozen=True)
class PartMark:
    """A point to mark in the 3D view.

    Attributes:
        kind: The part it belongs to.
        point_m: The point, in the coordinates of the model.
        label: Its number: that of the point for a runner and that of the part for an ingate.
        field: The field of the part that is being placed, or empty for a point of another part.
    """

    kind: PartKind
    point_m: Vector3
    label: str
    field: str = ""


@dataclass(frozen=True)
class PlacedPart:
    """What a click in the 3D view needs to know about the part that it is for.

    Attributes:
        kind: What the part is.
        direction: The direction that the plane for its points is perpendicular to, if it is valid.
        level_m: The level of this plane along ``direction``, if it is entered.
        runner: The runner that is drawn, if one is.
    """

    kind: PartKind
    direction: Vector3 | None
    level_m: float | None
    runner: RunnerPart | None


class GatingPartsPanel(QDockWidget):
    """Dock widget to enter, open and save the parts of a gating system.

    The window asks :meth:`maybe_save_changes` before it closes or shows another casting: closing
    the panel only hides it, and the parts stay. Every user-visible string is set in
    :meth:`retranslate_ui` and in :meth:`_refresh`.
    """

    parts_changed = Signal()
    """:meth:`parts` or :meth:`shapes` gives something else than before."""
    marks_changed = Signal()
    """:attr:`marks` or :attr:`placed_part` gives something else than before."""
    placing_requested = Signal(int, bool)
    """The user wants to start or to stop placing the part with this index in the 3D view."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("gatingPartsPanel")
        self.setAllowedAreas(
            Qt.DockWidgetArea.LeftDockWidgetArea | Qt.DockWidgetArea.RightDockWidgetArea
        )
        self._path: Path | None = None
        self._file_bytes: bytes | Unreadable | None = None
        """The content of the file when it was opened or saved last."""
        self._changed_outside = False
        """Whether the file was found to have another content than the panel knows."""
        self._loading = False
        self._mold_top: MoldOrientation | None = None
        self._surface: SurfaceMesh | None = None
        self._casting: tuple[NDArray[np.float64], float] | None = None
        """The center and the diagonal of the casting, in meters."""
        self._calculation = CalculationState()
        self._ingate_points_m: tuple[Vector3 | None, ...] = ()
        self._parts = GatingParts()
        self._shapes: dict[str, PartShape] = {}
        self._wrong: dict[int, list[NumberEntry]] = {}
        """The fields that are missing or wrong, by the index of their part."""
        self.forms: list[PartForm] = []
        """The parts in the order of the panel: sprue, runner, ingates, filter."""
        self._selected: PartForm | None = None
        """The part that was placed last, or is being placed."""
        self._can_place = False
        self._placing = False
        self._marked: object = None
        """What :attr:`marks_changed` was sent for last."""
        self.decimal_point: Callable[[], str] = lambda: C_DECIMAL_POINT
        """Decimal separator of the UI language (set by the window); a dot by default."""
        self.project_path: Callable[[], Path | None] = lambda: None
        """The file of the open project (set by the window), which a save must not replace."""
        # Qt lays the fields out anew only after a change of the font or of a text.
        self._width_timer = self._timer(self._fit_width)
        self._focus_timer = self._timer(self._show_focused)

        body = QWidget(self)
        body.setMinimumWidth(_PANEL_MIN_WIDTH_PX)
        self._body_layout = QVBoxLayout(body)
        self.stored_label = self._selectable_label(body)
        self.file_label = WrapAnywhereLabel(body)
        self.file_label.wrap_width_px = _WRAP_WIDTH_PX
        self._body_layout.addWidget(self.file_label)
        self.open_button = QPushButton(body)
        self.save_button = QPushButton(body)
        buttons = QHBoxLayout()
        buttons.addWidget(self.open_button)
        buttons.addWidget(self.save_button)
        self._body_layout.addLayout(buttons)
        self.status_label = self._selectable_label(body)
        self.calculation_label = self._selectable_label(body)
        self._forms_layout = QVBoxLayout()
        self._body_layout.addLayout(self._forms_layout)
        self.add_buttons = {kind: QPushButton(body) for kind in PartKind}
        adding = QGridLayout()
        for index, (kind, button) in enumerate(self.add_buttons.items()):
            adding.addWidget(button, index // 2, index % 2)
            button.clicked.connect(lambda _checked=False, kind=kind: self.add_part(kind))
        self._body_layout.addLayout(adding)
        self._body_layout.addStretch(1)
        self.scroll_area = set_scrollable_body(self, body)
        self.scroll_area.prefers_minimum_width = True
        self.open_button.clicked.connect(self.open_dialog)
        self.save_button.clicked.connect(self.save_dialog)
        self._set_tab_order()
        self._saved_state = self._state()
        self.retranslate_ui()

    def _timer(self, run: Callable[[], None]) -> QTimer:
        timer = QTimer(self)
        timer.setSingleShot(True)
        timer.setInterval(0)
        timer.timeout.connect(run)
        return timer

    def _selectable_label(self, body: QWidget) -> SelectableLabel:
        label = SelectableLabel(body)
        label.setTextFormat(Qt.TextFormat.PlainText)
        label.setWordWrap(True)
        self._body_layout.addWidget(label)
        return label

    # -- the parts ---------------------------------------------------------------------

    def parts(self) -> GatingParts:
        """The records of the complete parts; :attr:`is_complete` tells whether that is all."""
        return self._parts

    def shapes(self) -> dict[str, PartShape]:
        """The shapes to draw, by name: ``sprue``, ``runner``, ``ingate_1`` and on, ``filter``.

        An ingate keeps its number when one before it is not complete.
        """
        return dict(self._shapes)

    @property
    def is_complete(self) -> bool:
        """Whether every part of the panel is complete and can exist."""
        return not self._wrong

    @property
    def path(self) -> Path | None:
        """The file the parts were opened from or saved to last, or ``None``."""
        return self._path

    @property
    def is_modified(self) -> bool:
        """Whether the parts are not the ones of the file, or are in no file."""
        return self._state() != self._saved_state or self._changed_outside

    def forms_of(self, kind: PartKind) -> list[PartForm]:
        """The forms of the parts of one kind, in the order of their numbers."""
        return [form for form in self.forms if form.kind is kind]

    def add_part(self, kind: PartKind) -> None:
        """Add an empty part; its direction is the mold top, if the project has one.

        Nothing happens when there is a sprue, a runner or a filter already.
        """
        if kind is not PartKind.INGATE and self.forms_of(kind):
            return
        form = self._add_form(kind)
        self._loading = True
        try:
            if self._mold_top is not None:
                form.take_direction(self._mold_top, self.decimal_point())
        finally:
            self._loading = False
        self._on_forms_changed()
        form.entries[0].editor.setFocus()

    def delete_part(self, index: int) -> None:
        """Delete the part at ``index`` of :attr:`forms`; the ingates after it move up."""
        form = self.forms[index]
        # Before the form goes, or the focus lands wherever Qt puts it.
        others = self.forms[index + 1 :] or self.forms[:index][-1:]
        focus = others[0].entries[0].editor if others else self.add_buttons[form.kind]
        focus.setFocus()
        self._remove_form(form)
        self._on_forms_changed()

    # -- placing with the mouse ----------------------------------------------------------

    @property
    def selected_index(self) -> int | None:
        """Index in :attr:`forms` of the part that a click in the 3D view is for, or ``None``."""
        return None if self._selected is None else self.forms.index(self._selected)

    def select_part(self, index: int) -> None:
        """Choose the part that is placed and scroll to it; the focus stays.

        A runner without a level takes the one of its first point, so that a click does not leave
        the plane of the points that are there.
        """
        form = self.forms[index]
        if form.kind is PartKind.RUNNER and form.level.is_blank:
            first = next(filter(None, map(form.point_m, form.point_fields)), None)
            if first is not None:
                self._loading = True
                try:
                    form.set_level_of(first, self.decimal_point())
                finally:
                    self._loading = False
                self._refresh()
        if form is not self._selected:
            self._selected = form
            self._refresh()
            self.scroll_area.ensureWidgetVisible(form.heading)
            # Last: in a low window, where not both fit, the button that ends the placing counts.
            self.scroll_area.ensureWidgetVisible(form.place_button)

    def set_placing_state(self, *, available: bool, active: bool) -> None:
        """Show whether parts can be placed in the 3D view, and whether the selected one is."""
        if (available, active) != (self._can_place, self._placing):
            self._can_place, self._placing = available, active
            self._refresh()

    def set_point(self, name: str, point_m: Vector3) -> None:
        """Enter ``point_m`` in the field ``name`` of the selected part.

        :data:`NEXT_POINT` stands for the first point of a runner that is not set; when all are, one
        is added at the end.
        """
        form = self._selected
        if form is None:
            return
        self._loading = True
        try:
            count = len(form.point_fields)
            field = form.free_point() if name == NEXT_POINT else name
            form.set_vector(field, point_m, self.decimal_point())
            if len(form.point_fields) != count:
                self._retranslate_forms()
                self._set_tab_order()
        finally:
            self._loading = False
        self._refresh()

    def set_level_of(self, point_m: Vector3) -> None:
        """Take the level of ``point_m`` for the plane in which the selected part is placed."""
        if self._selected is None:
            return
        self._loading = True
        try:
            self._selected.set_level_of(point_m, self.decimal_point())
        finally:
            self._loading = False
        self._refresh()

    @property
    def marks(self) -> tuple[PartMark, ...]:
        """The points of the parts that are not complete and of the one that is being placed."""
        marks = []
        numbers = itertools.count(1)
        for form in self.forms:
            part_label = str(next(numbers)) if form.kind is PartKind.INGATE else ""
            is_placed = self._placing and form is self._selected
            if form.shape is not None and not is_placed:
                continue
            for name in form.point_fields:
                point_m = form.point_m(name)
                if point_m is not None:
                    number = point_number(name)
                    label = part_label if number is None else str(number)
                    marks.append(PartMark(form.kind, point_m, label, name if is_placed else ""))
        return tuple(marks)

    @property
    def placed_part(self) -> PlacedPart | None:
        """The part that a click in the 3D view is for, or ``None``."""
        form = self._selected
        if form is None:
            return None
        return PlacedPart(
            kind=form.kind,
            direction=form.direction(),
            level_m=form.level.value if form.has_level else None,
            runner=self._parts.runner if PartKind.RUNNER in self._shapes else None,
        )

    def _placing_note(self, form: PartForm) -> str:
        """What a click does for ``form``, or why it does nothing."""
        has_runner = PartKind.RUNNER in self._shapes
        has_direction, has_level = form.direction() is not None, form.level.value is not None
        has_plane = form.has_level and has_direction and has_level
        can_drag = {
            PartKind.SPRUE: has_runner or has_plane,
            PartKind.RUNNER: has_plane,
            PartKind.INGATE: True,
            PartKind.FILTER: has_runner,
        }[form.kind]
        match form.kind:
            case PartKind.RUNNER if not has_direction:
                text = self.tr(
                    "A click sets no point yet: the direction of the height is missing or wrong."
                )
            case PartKind.RUNNER if not has_level:
                text = self.tr(
                    "A click sets no point yet: the level of the plane is missing. Type it, or "
                    "click on the casting to take the level of that place."
                )
            case PartKind.RUNNER:
                text = self.tr(
                    "Each click sets the next point of the line, in the plane at this level."
                )
            case PartKind.SPRUE if has_runner and has_plane:
                text = self.tr(
                    "Click on the runner, or beside it in the plane at this level, to set the "
                    "center of the bottom."
                )
            case PartKind.SPRUE if has_runner:
                text = self.tr(
                    "Click on the runner to set the center of the bottom. A place beside it needs "
                    "the axis and the level of a plane: type the level, or click on the casting to "
                    "take the level of that place."
                )
            case PartKind.SPRUE if not has_direction:
                text = self.tr(
                    "A click sets no point yet: no runner is drawn, and the axis is missing or "
                    "wrong."
                )
            case PartKind.SPRUE if not has_level:
                text = self.tr(
                    "A click sets no point yet: no runner is drawn, and the level of the plane is "
                    "missing. Type it, or click on the casting to take the level of that place."
                )
            case PartKind.SPRUE:
                text = self.tr("A click sets the center of the bottom, in the plane at this level.")
            case PartKind.INGATE if has_runner:
                text = self.tr(
                    "Click on the casting to set the point there, and on the runner to set the "
                    "point on the runner."
                )
            case PartKind.INGATE:
                text = self.tr(
                    "Click on the casting to set the point there. The point on the runner needs a "
                    "runner that is drawn."
                )
            case PartKind.FILTER if has_runner:
                text = self.tr(
                    "Click on the runner to set the center of the box: the middle of the section "
                    "of the runner at that place."
                )
            case PartKind.FILTER:
                text = self.tr("A click sets no point yet: no runner is drawn.")
        dragging = self.tr("Drag a point to move it.") if can_drag else ""
        return " ".join(filter(None, (text, dragging, self.tr("Esc ends the placing."))))

    def _show_placing(self) -> None:
        for form in self.forms:
            active = self._placing and form is self._selected
            note = _breakable(self._placing_note(form), form.place_note) if active else ""
            form.show_placing(available=self._can_place, active=active, note=note)
            level = form.level
            is_number = level.is_blank or level.value is not None
            problems: dict[Entry, str] = {} if is_number else {level: self._no_number_text()}
            reading = self._reading_note(level)
            notes: dict[Entry, str] = {level: reading} if reading else {}
            form.level_line.show_messages(problems, notes)

    def _tell_marks(self) -> None:
        marked = self.marks, self.placed_part
        if marked != self._marked:
            self._marked = marked
            self.marks_changed.emit()

    # -- what the window tells -----------------------------------------------------------

    def take_ingate_point(self, number: int) -> None:
        """Take the point of the ingate ``number`` of the gating inputs as its casting point."""
        point_m = self._ingate_point_m(number)
        if point_m is None:
            return
        form = self.forms_of(PartKind.INGATE)[number - 1]
        self._loading = True
        try:
            form.set_vector("casting_point_m", point_m, self.decimal_point())
        finally:
            self._loading = False
        self._refresh()

    def _ingate_point_m(self, number: int) -> Vector3 | None:
        points = self._ingate_points_m
        return points[number - 1] if number <= len(points) else None

    def set_mold_top(self, mold_top: MoldOrientation | None) -> None:
        """Take the mold top of the project for new parts; no direction that is there changes."""
        if mold_top != self._mold_top:
            self._mold_top = mold_top
            self._refresh()

    def set_casting(self, surface: SurfaceMesh | None) -> None:
        """Take the surface of the shown casting; it is measured only when it is another one."""
        if surface is self._surface:
            return
        self._surface = surface
        self._casting = (
            None if surface is None else (surface.bounds_m.mean(axis=0), surface.diagonal_m)
        )
        self._refresh()

    def set_calculation(self, state: CalculationState) -> None:
        """Take the gating calculation whose areas are shown."""
        known = self._calculation
        # The calculation holds arrays, so it is compared by identity.
        if (known.outdated, known.areas_entered) != (state.outdated, state.areas_entered) or (
            known.current is not state.current
        ):
            self._calculation = state
            self._refresh()

    def set_ingate_points(self, points_m: Sequence[Vector3 | None]) -> None:
        """Take the points of the gating inputs, which are offered and never filled in."""
        if tuple(points_m) != self._ingate_points_m:
            self._ingate_points_m = tuple(points_m)
            self._refresh()

    def set_editable(self, editable: bool) -> None:
        """Allow changes, or not while a job runs that ends with another casting."""
        body = self.scroll_area.widget()
        if body is not None:
            body.setEnabled(editable)

    def clear(self) -> None:
        """Delete every part and forget the file, without a question about unsaved changes."""
        self._show_parts(GatingParts())
        self._path = None
        self._file_bytes = None
        self._changed_outside = False
        self._saved_state = self._state()
        self._refresh()

    def _add_form(self, kind: PartKind) -> PartForm:
        form = PartForm(self, kind)
        kinds = list(PartKind)
        index = sum(kinds.index(other.kind) <= kinds.index(kind) for other in self.forms)
        self._forms_layout.insertWidget(index, form)
        self.forms.insert(index, form)
        form.changed.connect(self._on_changed)
        form.edited.connect(self._focus_timer.start)
        form.points_changed.connect(self._on_forms_changed)
        form.delete_button.clicked.connect(lambda: self.delete_part(self.forms.index(form)))
        form.place_button.clicked.connect(
            lambda on: self.placing_requested.emit(self.forms.index(form), on)
        )
        form.take_point_button.clicked.connect(
            lambda: self.take_ingate_point(self.forms_of(PartKind.INGATE).index(form) + 1)
        )
        return form

    def _remove_form(self, form: PartForm) -> None:
        self.forms.remove(form)
        if form is self._selected:
            self._selected = None
        self._forms_layout.removeWidget(form)
        form.hide()
        form.deleteLater()

    def _show_parts(self, parts: GatingParts) -> None:
        shown: list[GatingPart | None] = [parts.sprue, parts.runner, *parts.ingates, parts.filter]
        self._loading = True
        try:
            for form in list(self.forms):
                self._remove_form(form)
            for part in shown:
                if part is not None:
                    self._add_form(part.kind).show_part(part, self.decimal_point())
        finally:
            self._loading = False
        self._retranslate_forms()
        self._set_tab_order()
        self.scroll_area.verticalScrollBar().setValue(0)

    def _on_forms_changed(self) -> None:
        self._retranslate_forms()
        self._set_tab_order()
        self._refresh()
        self._focus_timer.start()

    def _on_changed(self) -> None:
        if not self._loading:
            self._refresh()

    def entered(self) -> object:
        """Everything entered, equal for equal inputs: tells whether something was typed since."""
        return self._state()

    def _state(self) -> object:
        return tuple(form.state() for form in self.forms)

    # -- layout ------------------------------------------------------------------------

    def _set_tab_order(self) -> None:
        """Let Tab follow the panel down: Qt puts a new part after everything else."""
        stops = [
            widget
            for widget in in_layout_order(self._body_layout)
            if widget.focusPolicy() & Qt.FocusPolicy.TabFocus or isinstance(widget, SelectableLabel)
        ]
        for before, after in itertools.pairwise([self.scroll_area, *stops]):
            QWidget.setTabOrder(before, after)

    def _show_focused(self) -> None:
        """Scroll to the field that has the focus, with what stands below it."""
        # A widget that was added or shown just now gets its place first.
        QCoreApplication.sendPostedEvents(None, QEvent.Type.LayoutRequest)
        focused, body = self.focusWidget(), self.scroll_area.widget()
        if focused is None or body is None or not body.isAncestorOf(focused):
            return
        line = focused.parentWidget()
        while line is not None and line is not body and not isinstance(line, _Line):
            line = line.parentWidget()
        if isinstance(line, _Line):
            self.scroll_area.ensureWidgetVisible(line)
        self.scroll_area.ensureWidgetVisible(focused)

    def _fit_width(self) -> None:
        fit_width_to_body(self.scroll_area)

    # -- checks ------------------------------------------------------------------------

    def _refresh(self) -> None:
        """Check the parts, show what is wrong, and tell when the complete ones changed."""
        self._wrong = {}
        shapes: dict[str, PartShape] = {}
        complete: list[GatingPart] = []
        numbers = itertools.count(1)
        for index, form in enumerate(self.forms):
            number = next(numbers) if form.kind is PartKind.INGATE else 0
            problems = self._problems(form)
            if problems:
                self._wrong[index] = [entry for entry in form.entries if entry in problems]
            part = form.part() if form.shape is not None else None
            is_far = form.shape is not None and self._is_far(form.shape)
            if part is not None:
                complete.append(part)
            if form.shape is not None and not is_far:
                shapes[f"{form.kind}_{number}" if number else form.kind.value] = form.shape
            self._show_messages(form, problems, is_far=is_far)
            self._show_areas(form, number)
            if number:
                form.take_point_button.setEnabled(self._ingate_point_m(number) is not None)
        for kind, button in self.add_buttons.items():
            button.setEnabled(kind is PartKind.INGATE or not self.forms_of(kind))
        self.file_label.set_full_text(self.file_text())
        self.status_label.setText(self.status_text())
        self.calculation_label.setText(self._calculation_text())
        self._width_timer.start()
        self._take(_collected(complete), shapes)
        self._show_placing()  # after the shapes, which tell whether a runner is drawn
        self._tell_marks()

    def _take(self, parts: GatingParts, shapes: dict[str, PartShape]) -> None:
        changed = parts != self._parts or shapes.keys() != self._shapes.keys()
        # The shapes follow from the parts, but one is dropped or named anew without a new record.
        self._parts = parts
        if changed:
            self._shapes = shapes
            self.parts_changed.emit()

    def _is_far(self, shape: PartShape) -> bool:
        """Whether the 3D view could not show the part together with the casting."""
        if self._casting is None:
            return False
        center_m, diagonal_m = self._casting
        distances_m = np.linalg.norm(shape.points_m - center_m, axis=1)
        return float(distances_m.max()) > FARTHEST_DIAGONALS * diagonal_m

    def _show_messages(self, form: PartForm, problems: dict[Entry, str], *, is_far: bool) -> None:
        notes: dict[Entry, str] = {
            entry: note for entry in form.entries if (note := self._reading_note(entry))
        }
        direction_note = self._direction_note(form)
        _show_note(form.direction_note, direction_note)
        _show_note(
            form.part_note,
            self.tr(
                "Not drawn: the part reaches so far from the casting that the 3D view cannot show "
                "both. Check the numbers and the unit, mm."
            )
            if is_far
            else "",
        )
        direction_line = form.lines[form.direction_field]
        for line in dict.fromkeys(form.lines.values()):
            line.show_messages(problems, notes, direction_note if line is direction_line else "")

    def _problems(self, form: PartForm) -> dict[Entry, str]:
        """The fields of ``form`` that are missing or wrong, each with a sentence that says why."""
        no_number = self._no_number_text()
        problems: dict[Entry, str] = {}
        for line in dict.fromkeys(form.lines.values()):
            blank = [entry for entry in line.entries if entry.is_blank]
            names = ", ".join(entry.label.text() for entry in blank)
            problems |= dict.fromkeys(blank, self.tr("Missing: {fields}.").format(fields=names))
        for entry in form.entries:
            if not entry.is_blank and entry.value is None:
                problems[entry] = no_number
        for error in form.check():
            text = self._error_text(form, error)
            problems |= {entry: text for entry in form.entries_of(error) if entry not in problems}
        return problems

    def _no_number_text(self) -> str:
        return self.tr(
            "Not a number. Type digits with a comma or a dot as the decimal separator, and "
            "no blanks."
        )

    def _error_text(self, form: PartForm, error: PartError) -> str:
        """Why a part cannot exist, in the UI language."""
        values: dict[str, object] = {"field": self._field_text(form, error.fields[0])}
        numbers = [index + 1 for index in error.points]
        values |= dict(zip(("first", "second"), numbers, strict=False))
        match error.problem:
            case PartProblem.NOT_POSITIVE:
                text = self.tr("{field}: enter a number greater than 0.")
            case PartProblem.TOO_SMALL:
                text = self.tr("{field}: enter a number greater than {limit}.")
                limit = format_significant(m_to_mm(SAME_POINT_M))
                values["limit"] = localize_number(limit, self.decimal_point())
            case PartProblem.TOO_LARGE:
                text = self.tr("{field}: the number is too large. Check it and the unit, mm.")
            case PartProblem.BAD_ANGLE:
                text = self.tr("{field}: enter an angle from 0 to less than 90 degrees.")
            case PartProblem.CLOSED_SECTION:
                text = self.tr(
                    "With this draft, width and height no width is left at the top of the section."
                )
            case PartProblem.ZERO_DIRECTION:
                text = self.tr("{field}: x, y and z must not all be 0.")
            case PartProblem.UP_ALONG_INGATE:
                text = self.tr("The direction of the height must not run along the ingate.")
            case PartProblem.UP_ALONG_FILTER:
                text = self.tr(
                    "The direction of the face height must not run along that of the metal."
                )
            case PartProblem.SAME_ENDS:
                text = self.tr("The point on the runner and the point on the casting are the same.")
            case PartProblem.TOO_FEW_POINTS:
                text = self.tr("The line needs at least two points.")
            case PartProblem.SAME_POINTS:
                text = self.tr("The points {first} and {second} are the same.")
            case PartProblem.NO_PLANE:
                text = self.tr("The points of the line do not lie in one plane.")
            case PartProblem.UP_NOT_PERPENDICULAR:
                text = self.tr(
                    "The direction of the height must be perpendicular to every piece of the line."
                )
            case PartProblem.TURNS_BACK:
                text = self.tr("The line turns back on itself at the point {first}.")
            case PartProblem.LINE_MEETS_ITSELF:
                text = self.tr(
                    "The line crosses or touches itself: the piece that starts at the point "
                    "{first} meets the one that starts at the point {second}."
                )
            case PartProblem.PIECE_TOO_SHORT:
                text = self.tr(
                    "The piece from the point {first} to the point {second} is too short for its "
                    "corners at this width."
                )
            case PartProblem.SIDES_MEET:
                text = self.tr(
                    "At this width two parts of the runner meet away from a corner of the line."
                )
        return text.format(**values)

    def _reading_note(self, entry: NumberEntry) -> str:
        """What a typed number was read as, if it could have a thousands separator."""
        reading = entry.other_reading
        if reading is None:
            return ""
        value, grouped = reading
        return self.tr(
            "Read as {value}. Type {grouped} without a separator if that is meant."
        ).format(value=localize_number(value, self.decimal_point()), grouped=grouped)

    def _direction_note(self, form: PartForm) -> str:
        """Where the direction of the part comes from, or why a new part has none."""
        if form.has_direction_of_mold_top and form.direction_from is not None:
            point = self.decimal_point()
            taken = mold_top_label(form.direction_from, point)
            if self._mold_top == form.direction_from:
                return self.tr("The direction is the mold top of the project: {direction}.").format(
                    direction=taken
                )
            if self._mold_top is None:
                return self.tr(
                    "The direction was taken from the mold top {direction}, which the project no "
                    "longer has. Check the direction."
                ).format(direction=taken)
            return self.tr(
                "The direction was taken from the mold top {direction}, but the mold top is now "
                "{now}. Check the direction."
            ).format(direction=taken, now=mold_top_label(self._mold_top, point))
        blank = all(entry.is_blank for entry in form.fields[form.direction_field])
        if self._mold_top is None and blank:
            return self.tr("The direction is empty because no mold top is chosen.")
        return ""

    # -- areas -------------------------------------------------------------------------

    def _show_areas(self, form: PartForm, number: int) -> None:
        """Show the area of the entered sizes and that of the calculation, each by its name."""
        entered_m2 = form.area_m2()
        lines = []
        if entered_m2 is not None:
            lines.append(self._entered_area_text(form.kind).format(area=self._area(entered_m2)))
        cell, text = self._calculated_area(form.kind, number)
        if cell is not None and cell.value_si is not None:
            lines.append(text.format(number=number, area=cell.text))
            if entered_m2 is not None:
                lines.append(
                    self.tr("Entered sizes minus calculation: {difference} cm²").format(
                        difference=self._difference(entered_m2, cell.value_si)
                    )
                )
        elif number and self._calculation.current is not None:
            lines.append(
                self.tr("The calculation gives no area for ingate {number}.").format(number=number)
            )
        _show_note(form.area_label, "\n".join(lines))

    def _area(self, area_m2: float) -> str:
        """``area_m2`` in cm², as the panel "Gating calculation" writes it."""
        return localize_number(_area_text(area_m2), self.decimal_point())

    def _difference(self, entered_m2: float, calculated_m2: float) -> str:
        """The difference in cm² of the two areas as they are shown, so that the lines add up."""
        difference = Decimal(_area_text(entered_m2)) - Decimal(_area_text(calculated_m2))
        text = f"{difference.normalize():+f}" if difference else "0"
        return localize_number(text, self.decimal_point())

    def _entered_area_text(self, kind: PartKind) -> str:
        if kind is PartKind.SPRUE:
            return self.tr("Area at the bottom from the entered sizes: {area} cm²")
        return self.tr("Section area from the entered sizes: {area} cm²")

    def _calculated_area(self, kind: PartKind, number: int) -> tuple[GatingCell | None, str]:
        """The area that the panel "Gating calculation" shows for the part, and its name."""
        calculation = self._calculation.current
        if calculation is None or kind is PartKind.FILTER:
            return None, ""
        rows = gating_rows(calculation, self.decimal_point())
        if kind is PartKind.INGATE:
            cell = rows.ingates[number - 1].area if number <= len(rows.ingates) else None
            if self._calculation.areas_entered:
                return cell, self.tr(
                    "Area of ingate {number} entered in the panel Gating inputs: {area} cm²"
                )
            return cell, self.tr("Area of ingate {number} of the calculation: {area} cm²")
        if kind is PartKind.SPRUE:
            quantity = GatingQuantity.SPRUE_BOTTOM_AREA
            text = self.tr("Sprue bottom area of the calculation: {area} cm²")
        else:
            quantity = GatingQuantity.RUNNER_AREA
            text = self.tr("Runner area of the calculation: {area} cm²")
        return next((row.cell for row in rows.rows if row.quantity is quantity), None), text

    def _calculation_text(self) -> str:
        """Why no calculated area is shown, if none is."""
        state = self._calculation
        if state.current is None and state.outdated:
            return self.tr(
                "The gating calculation is outdated, so its areas are not shown. Calculate again."
            )
        if state.current is None:
            return self.tr("No calculated areas: there is no gating calculation.")
        if state.current.sizing is None:
            return self.tr("No calculated areas: the gating calculation has no pour time.")
        return ""

    # -- files -------------------------------------------------------------------------

    def _file_filter(self) -> str:
        return self.tr("Gating system parts (*{suffix})").format(suffix=_FILE_SUFFIX)

    def open_dialog(self) -> bool:
        """Let the user choose a file and open it; return whether it was opened."""
        chosen, _filter = QFileDialog.getOpenFileName(
            self,
            self.tr("Open gating system parts"),
            "" if self._path is None else str(self._path),
            ";;".join((self._file_filter(), self.tr("All files (*)"))),
        )
        return bool(chosen) and self.open_file(Path(chosen))

    def open_file(self, path: Path) -> bool:
        """Show the parts of the file ``path`` instead of these; return whether that was done.

        Unsaved changes are offered for saving first. A file with an error leaves the panel as it
        was, and a message says what is wrong with it.
        """
        # Before the file is read: the user may save the changes to this very file.
        if not self.maybe_save_changes():
            return False
        # Read before the parts: a change in between leads to a question too many, not to a loss.
        file_bytes = present_bytes(path)
        try:
            parts = read_gating_parts_file(path)
        except GatingPartsFileError as error:
            _log.warning("cannot open gating system parts: %s", error)
            unchanged = self.tr("{name} was not opened. The parts in the panel did not change.")
            self._show_error(
                self.tr("Cannot open gating system parts"),
                f"{unchanged.format(name=path.name)}\n\n{self._english_text(error.message)}",
            )
            return False
        self._show_parts(parts)
        self._path = path
        self._file_bytes = file_bytes
        self._changed_outside = False
        self._saved_state = self._state()
        self._refresh()
        return True

    def save_dialog(self) -> bool:
        """Let the user choose a file and save the parts to it; return whether that was done."""
        if not self._can_save():
            return False
        chosen, _filter = QFileDialog.getSaveFileName(
            self,
            self.tr("Save gating system parts"),
            "" if self._path is None else str(self._path),
            self._file_filter(),
        )
        if not chosen:
            return False
        path = Path(chosen)
        if _FILE_SUFFIX in (file_suffix(path).lower(), path.name.lower()):
            return self.save_file(path)
        # The dialog asked about the name without the suffix only.
        return self._save(path.with_name(path.name + _FILE_SUFFIX), ask_if_exists=True)

    def save_file(self, path: Path) -> bool:
        """Save the parts to ``path``, replacing it; return whether that was done.

        Nothing is written without a part or with one that is not complete, and a message says so.
        The user is asked first when another program changed the file of the panel, and may then
        choose another file. The file of the open project and a name that ends in ``.mrcast`` are
        refused with a message, also through a link.
        """
        return self._save(path, ask_if_exists=False)

    def _save(self, path: Path, *, ask_if_exists: bool) -> bool:
        """As :meth:`save_file`; with ``ask_if_exists`` every existing file needs a question."""
        if not self._can_save():
            return False
        parts, state = self._parts, self._state()
        content = gating_parts_file_text(parts).encode("utf-8")
        present = present_bytes(path)
        if self._is_refused(path):
            return False
        while True:
            loss = self._loss(path, present, content)
            if loss:
                if self._path is not None and is_same_file(path, self._path):
                    self._note_lost_file()  # first: the user may answer that nothing is written
                exists = [self._exists_question(path)] if ask_if_exists else []
                answer = self._ask_about_loss([*exists, loss])
            elif ask_if_exists and not self._may_replace(path):
                answer = Replace.CANCEL
            else:
                answer = Replace.YES
            if answer is Replace.CANCEL:
                return False
            if answer is Replace.OTHER_FILE:
                return self.save_dialog()
            # The file may have changed while the question was open.
            asked_about, present = present, present_bytes(path)
            # It may also have become a link, or the file of the project that a job has opened.
            if self._is_refused(path):
                return False
            if present == asked_about:
                break
        try:
            write_gating_parts_file(path, parts)
        except GatingPartsFileError as error:
            _log.warning("cannot save gating system parts: %s", error)
            self._show_not_saved(path, self._english_text(error.message))
            return False
        self._path = path
        self._file_bytes = content
        self._changed_outside = False
        self._saved_state = state
        self._refresh()
        return True

    def _is_refused(self, path: Path) -> bool:
        """Whether a save to ``path`` would, or could, replace a project; if so, say why.

        The writer follows links, so a link to a project counts as the project.
        """
        project = self.project_path()
        error = None if project is None else project_error(path, project)
        if error is not None:
            _log.warning("cannot save parts: %s may be the open project (%r)", path, error)
            self._show_not_saved(path, describe_error(error))
            return True
        if leads_to_project_name(path):
            _log.warning("cannot save parts: %s leads to the name of a project", path)
            self._show_not_saved(
                path,
                self.tr(
                    "The name ends in .mrcast, the suffix of a project, or is a link to such a "
                    "file."
                ),
            )
            return True
        return False

    def _can_save(self) -> bool:
        """Whether every part is complete; if not, say so and go to the first field to correct."""
        if self.forms and not self._wrong:
            return True
        self._note_lost_file()
        title = self.tr("Cannot save gating system parts")
        if not self.forms:
            self._show_error(title, self.tr("There is no part to save."))
            return False
        first = next(iter(self._wrong.values()))[0]
        self._show_error(
            title,
            " ".join(
                (
                    self._wrong_text(),
                    self.tr("The parts are saved only when every one is complete."),
                    self.tr("The first field to correct is: {field}").format(field=first.name),
                )
            ),
        )
        first.editor.setFocus()
        self._focus_timer.start()
        return False

    def _exists_question(self, path: Path) -> str:
        return self.tr("{name} already exists. Do you want to replace it?").format(name=path.name)

    def _loss(self, path: Path, present: bytes | Unreadable | None, content: bytes) -> str:
        """What is lost, for the user, when ``content`` replaces ``present`` in ``path``.

        Empty when nothing is that the file dialog does not tell.
        """
        if isinstance(present, Unreadable):
            return self.tr(
                "{name} cannot be read, so changes by another program may be lost. The reason, in "
                "English: {reason}"
            ).format(name=path.name, reason=present)
        if present is None or present in (content, self._file_bytes):
            return ""
        if self._path is None or not is_same_file(path, self._path):
            return ""
        return self.tr(
            "Another program changed {name} after it was opened or saved here. Saving replaces "
            "those changes with the parts in the panel."
        ).format(name=path.name)

    def _ask_about_loss(self, texts: Sequence[str]) -> Replace:
        """Ask whether to replace the file although something is lost; Cancel is the default."""
        consequence = self.tr("Cancel writes nothing and keeps the parts in the panel.")
        box = self._message_box(self.tr("Replace file"), "\n\n".join((*texts, consequence)))
        replace_button = box.addButton(self.tr("Replace"), QMessageBox.ButtonRole.AcceptRole)
        other_button = box.addButton(
            self.tr("Choose another file..."), QMessageBox.ButtonRole.ActionRole
        )
        cancel_button = box.addButton(QMessageBox.StandardButton.Cancel)
        box.setEscapeButton(cancel_button)
        box.setDefaultButton(cancel_button)
        box.exec()
        clicked = box.clickedButton()
        if clicked is replace_button:
            return Replace.YES
        return Replace.OTHER_FILE if clicked is other_button else Replace.CANCEL

    def _may_replace(self, path: Path) -> bool:
        """Whether ``path`` does not exist, or the user agrees to replace it."""
        try:
            if not path_exists(path):
                return True
        except OSError:
            return True  # writing the file fails too, and says why
        answer = QMessageBox.question(
            self,
            self.tr("Replace file"),
            plain_box_text(self._exists_question(path)),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        return answer == QMessageBox.StandardButton.Yes

    def maybe_save_changes(self) -> bool:
        """Offer to save unsaved changes; return whether the caller may go on.

        Without a part, or with one that is not complete, nothing can be saved: then the question
        says so and offers only to discard the changes. ``False`` when the user cancels, or wants to
        save but the parts were not saved.
        """
        if not self.is_modified:
            return True
        buttons = QMessageBox.StandardButton
        title = self.tr("Unsaved changes")
        if not self.forms or self._wrong:
            reason = self._wrong_text() if self.forms else self.tr("There is no part to save.")
            question = " ".join(
                (
                    self.tr(
                        "The parts of the gating system have unsaved changes. They cannot be saved "
                        "as they are."
                    ),
                    reason,
                    self.tr("Discard the changes?"),
                )
            )
            answer = QMessageBox.question(
                self, title, question, buttons.Discard | buttons.Cancel, buttons.Cancel
            )
            return answer == buttons.Discard
        answer = QMessageBox.question(
            self,
            title,
            self.tr("The parts of the gating system have unsaved changes. Save them?"),
            buttons.Save | buttons.Discard | buttons.Cancel,
            buttons.Save,
        )
        if answer == buttons.Save:
            return self.save_dialog()
        return answer == buttons.Discard

    def _english_text(self, message: str) -> str:
        """``message`` of the reader or the writer, which is not translated, with a word on that."""
        return self.tr("The reason, in English: {reason}").format(reason=message)

    def _note_lost_file(self) -> None:
        """Count the parts as unsaved if, and only if, the file of the panel has not got them."""
        if self._path is not None:
            self._changed_outside = present_bytes(self._path) != self._file_bytes
            self._refresh()

    def _show_not_saved(self, path: Path, reason: str) -> None:
        self._note_lost_file()  # first: the message then stands beside "Unsaved changes"
        problem = self.tr("{name} was not saved.").format(name=path.name)
        self._show_error(self.tr("Cannot save gating system parts"), f"{problem}\n\n{reason}")

    def _show_error(self, title: str, text: str) -> None:
        self._message_box(title, text).exec()

    def _message_box(self, title: str, text: str) -> QMessageBox:
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Warning)
        # A file name may contain "<": never read it as rich text.
        box.setTextFormat(Qt.TextFormat.PlainText)
        box.setWindowTitle(title)
        box.setText(text)
        return box

    # -- texts -------------------------------------------------------------------------

    def changeEvent(self, event: QEvent) -> None:
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()
        super().changeEvent(event)
        # Qt may send a font change from the base constructor, before the timer exists.
        if event.type() in (QEvent.Type.FontChange, QEvent.Type.StyleChange) and hasattr(
            self, "_width_timer"
        ):
            self._width_timer.start()

    def retranslate_ui(self) -> None:
        """Set every user-visible string in the current language."""
        self.setWindowTitle(self.tr("Gating system"))
        self.stored_label.setText(
            self.tr(
                "Not stored in the project: save the parts to a file of their own. The sizes are "
                "yours to enter; the program proposes none and does not check whether the parts "
                "touch each other or the casting."
            )
        )
        self.open_button.setText(self.tr("Open..."))
        self.save_button.setText(self.tr("Save..."))
        for kind, text in (
            (PartKind.SPRUE, self.tr("Add a sprue")),
            (PartKind.RUNNER, self.tr("Add a runner")),
            (PartKind.INGATE, self.tr("Add an ingate")),
            (PartKind.FILTER, self.tr("Add a filter")),
        ):
            self.add_buttons[kind].setText(text)
        self._retranslate_forms()
        # The separator follows the language; the values do not change with it.
        self._loading = True
        try:
            for form in self.forms:
                for entry in (*form.entries, form.level):
                    entry.show_decimal_point(self.decimal_point())
        finally:
            self._loading = False
        self._refresh()

    def _part_text(self, form: PartForm) -> str:
        """The name of a part in the panel."""
        match form.kind:
            case PartKind.SPRUE:
                return self.tr("Sprue")
            case PartKind.RUNNER:
                return self.tr("Runner")
            case PartKind.INGATE:
                number = self.forms_of(PartKind.INGATE).index(form) + 1
                return self.tr("Ingate {number}").format(number=number)
            case PartKind.FILTER:
                return self.tr("Filter")

    def _field_text(self, form: PartForm, name: str) -> str:
        """The label of a field, or the caption of a point or a direction."""
        number = point_number(name)
        if number is not None:
            return self.tr("Point {number} of the line (mm)").format(number=number)
        up = (
            self.tr("Direction of the face height")
            if form.kind is PartKind.FILTER
            else self.tr("Direction of the height")
        )
        return {
            "top_d_m": self.tr("Diameter at the top (mm)"),
            "bottom_d_m": self.tr("Diameter at the bottom (mm)"),
            "height_m": self.tr("Height (mm)"),
            "bottom_m": self.tr("Center of the bottom (mm)"),
            "axis": self.tr("Axis from the bottom to the top"),
            "width_m": self.tr("Width of the base (mm)"),
            "draft_angle_rad": self.tr("Draft of each side (degrees)"),
            "points_m": self.tr("Line of the runner (mm)"),
            "up": up,
            "runner_overlap_m": self.tr("Length inside the runner (mm)"),
            "casting_overlap_m": self.tr("Length inside the casting (mm)"),
            "runner_point_m": self.tr("Point on the runner, middle of the base (mm)"),
            "casting_point_m": self.tr("Point on the casting, middle of the base (mm)"),
            "face_width_m": self.tr("Width of the face (mm)"),
            "face_height_m": self.tr("Height of the face (mm)"),
            "thickness_m": self.tr("Thickness (mm)"),
            "center_m": self.tr("Center of the box (mm)"),
            "direction": self.tr("Direction of the metal through the filter"),
        }[name]

    def _level_text(self, form: PartForm) -> str:
        if form.kind is PartKind.SPRUE:
            return self.tr("Level of the plane for the clicks, along the axis (mm)")
        return self.tr("Level of the plane for the clicks, along the height (mm)")

    def _retranslate_forms(self) -> None:
        for form in self.forms:
            part = self._part_text(form)
            form.heading.setText(part)
            form.delete_button.setText(self.tr("Delete"))
            form.delete_button.setAccessibleName(self.tr("Delete: {part}").format(part=part))
            form.place_button.setText(self.tr("Place in the 3D view"))
            form.place_button.setAccessibleName(
                self.tr("Place in the 3D view: {part}").format(part=part)
            )
            form.level.set_label(self._level_text(form), part)
            for name, entries in form.fields.items():
                text = self._field_text(form, name)
                if len(entries) == 1:
                    entries[0].set_label(text, part)
                    continue
                form.lines[name].caption.setText(text)
                for component, entry in zip(COMPONENTS, entries, strict=True):
                    entry.set_label(component, f"{part}, {text}")
            form.add_point_button.setText(self.tr("Add a point to the line"))
            for number, button in enumerate(form.point_buttons, start=1):
                button.setText(self.tr("Delete"))
                button.setAccessibleName(
                    self.tr("Delete the point {number} of the line").format(number=number)
                )
            if form.kind is PartKind.INGATE:
                number = self.forms_of(PartKind.INGATE).index(form) + 1
                form.take_point_button.setText(
                    self.tr("Take the point of ingate {number} from Gating inputs").format(
                        number=number
                    )
                )

    def file_text(self) -> str:
        """Return the file of the parts and whether something is not saved."""
        if self._path is None:
            name = self.tr("File: none yet")
        else:
            name = self.tr("File: {name}").format(name=self._path.name)
        if not self.is_modified:
            return name
        unsaved = self.tr("Unsaved changes")
        return f"{name}\n{unsaved}"

    def status_text(self) -> str:
        """Return how many parts there are, and which of them are not complete."""
        if not self.forms:
            return self.tr("There is no part yet.")
        count = self.tr("Parts: {count}.").format(count=len(self.forms))
        rest = self._wrong_text() if self._wrong else self.tr("No value is missing or wrong.")
        return f"{count} {rest}"

    def _wrong_text(self) -> str:
        names = ", ".join(self._part_text(self.forms[index]) for index in self._wrong)
        return self.tr("Parts with a missing or wrong value: {names}.").format(names=names)


def _area_text(area_m2: float) -> str:
    return format_significant(m2_to_cm2(area_m2), _AREA_DIGITS)


def _show_note(label: QLabel, text: str) -> None:
    label.setText(_breakable(text, label))
    label.setVisible(bool(text))


def _collected(parts: Sequence[GatingPart]) -> GatingParts:
    """The record with ``parts``, of which only ingates can be several."""
    return GatingParts(
        sprue=next((part for part in parts if isinstance(part, SpruePart)), None),
        runner=next((part for part in parts if isinstance(part, RunnerPart)), None),
        ingates=tuple(part for part in parts if isinstance(part, IngatePart)),
        filter=next((part for part in parts if isinstance(part, FilterPart)), None),
    )
