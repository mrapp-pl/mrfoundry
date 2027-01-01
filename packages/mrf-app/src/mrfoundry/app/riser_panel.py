"""Dock widget with the list of the risers beside the casting.

:class:`RiserPanel` lets the engineer enter the cylindrical risers of a casting, one block of fields
for each :class:`~mrfoundry.app.riser_rows.RiserRow`, and opens and saves them as the JSON file of
:mod:`mrfoundry.app.riser_file`. It sizes and checks no riser, and nothing is stored in the project;
the window can add risers with the sizes and places of the panel "Riser proposals"
(:meth:`RiserPanel.add_sized_risers`).
Lengths are entered in mm; :mod:`mrfoundry.app.riser_rows` converts them.

A new riser has an id of its own and no size, kind or base point: a value that the engineer has to
give starts empty and is named as missing. Its axis starts as the mold top of the project, if there
is one, and a note says so as long as the axis is still that direction. The axis never follows a
later change of the mold top by itself; the note then names both.

An axis of any length but zero is accepted, because the record holds the unit vector. The fields
show that vector as soon as the user leaves the axis or presses Enter in it, not while the three
values are being typed (:meth:`RiserPanel._show_unit_axes`).

The list for the other parts of the window
------------------------------------------

:meth:`RiserPanel.riser_specs` gives the records of the risers that are valid now, and
:attr:`RiserPanel.risers_changed` says when they became others. A riser with a missing or wrong
value is not among them, nor is one whose id a riser before it has.

What is wrong with a riser
--------------------------

The checks and their messages are those of :mod:`mrfoundry.app.riser_rows`; this module has their
translations. A message stands below the line with the field that is wrong, and the label of the
field is bold. Only what is typed into a number field and is no number is checked here.

A number is entered and shown as in the panel "Gating inputs": a comma and a dot are both the
decimal separator, a note says how a number was read that could have a thousands separator, and a
loaded value that is shown rounded keeps its exact value until its text is changed.

The 3D view
-----------

The window draws the risers from :attr:`RiserPanel.base_points_m` and
:attr:`RiserPanel.specs_by_riser` whenever :attr:`RiserPanel.drawing_changed` says so. Each riser
has a button that asks to place it with the mouse (:attr:`RiserPanel.placing_requested`); the window
answers with :meth:`RiserPanel.set_base_point`. The riser whose button was pressed or that was
clicked in the view last is the selected one: its heading is highlighted.

Saving
------

Only a complete list is saved, so that no file lacks a riser that the panel shows: the message says
which riser is not complete. As in the panel "Gating inputs", the panel asks before it replaces what
another program changed in its file, and never writes to a project.
"""

from __future__ import annotations

import itertools
import logging
import math
from collections.abc import Callable, Iterator, Sequence
from pathlib import Path
from typing import Final, get_args

from PySide6.QtCore import QCoreApplication, QEvent, Qt, QTimer, Signal
from PySide6.QtGui import QPalette
from PySide6.QtWidgets import (
    QDockWidget,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from mrfoundry.app.error_texts import describe_error, plain_box_text
from mrfoundry.app.file_suffix import file_suffix
from mrfoundry.app.input_entries import (
    Allowed,
    ChoiceEntry,
    Entry,
    NumberEntry,
    TextEntry,
    in_layout_order,
)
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
from mrfoundry.app.riser_file import (
    RiserFileError,
    read_riser_file,
    riser_file_text,
    write_riser_file,
)
from mrfoundry.app.riser_rows import (
    RiserProblem,
    RiserRow,
    RiserRowMessage,
    duplicate_id_messages,
    row_from_spec,
    spec_from_row,
    unit_axis,
)
from mrfoundry.app.side_panel import (
    SelectableLabel,
    WrapAnywhereLabel,
    break_long_words,
    fit_width_to_body,
    set_scrollable_body,
)
from mrfoundry.core.constants import SourceRef
from mrfoundry.core.risers import RiserKind, RiserPlacement, RiserSpec
from mrfoundry.core.units import m_to_mm, mm_to_m
from mrfoundry.project import MoldOrientation

__all__ = ["RiserPanel"]

_log = logging.getLogger(__name__)

_PANEL_MIN_WIDTH_PX = 320
_WRAP_WIDTH_PX = 260
"""A word wider than this, such as a file name, breaks at any character."""
_FILE_SUFFIX = ".json"
_COMPONENTS: Final = ("x", "y", "z")
_NEW_ID = "riser_{number}"

type _Point = tuple[float, float, float]


def _breakable(text: str, label: QLabel) -> str:
    """``text`` for ``label``: a long word in it, such as an id, must not widen the panel."""
    return break_long_words(text, label.fontMetrics(), _WRAP_WIDTH_PX)


class _Line(QWidget):
    """Fields side by side, with what is wrong with them, or a note, below all of them."""

    def __init__(self, parent: QWidget, *entries: Entry, caption: bool = False) -> None:
        super().__init__(parent)
        self.entries = entries
        self.caption = self._label()
        self.caption.setVisible(caption)
        self.problem_label = self._label()
        font = self.problem_label.font()
        font.setBold(True)
        self.problem_label.setFont(font)
        self.note_label = self._label()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.caption)
        fields = QHBoxLayout()
        for entry in entries:
            fields.addWidget(entry, 1)
        layout.addLayout(fields)
        layout.addWidget(self.problem_label)
        layout.addWidget(self.note_label)
        self.show_messages({}, {})

    def _label(self) -> QLabel:
        label = QLabel(self)
        label.setTextFormat(Qt.TextFormat.PlainText)
        label.setWordWrap(True)
        return label

    def show_messages(
        self, problems: dict[Entry, str], notes: dict[Entry, str], beside: str = ""
    ) -> None:
        """Show the messages about the fields; a screen reader gets each with its field.

        ``beside`` is a text about all of them that another label shows.
        """
        for label, texts in ((self.problem_label, problems), (self.note_label, notes)):
            # One message can be about two of the fields.
            shown = dict.fromkeys(texts[entry] for entry in self.entries if entry in texts)
            label.setText(_breakable("\n".join(shown), label))
            label.setVisible(bool(shown))
        for entry in self.entries:
            font = entry.label.font()
            font.setBold(entry in problems)
            entry.label.setFont(font)
            entry.set_messages("", "", (problems.get(entry, ""), notes.get(entry, ""), beside))


class _RiserForm(QWidget):
    """The fields of one riser: a heading, a button to delete it, and its lines."""

    changed = Signal()
    edited = Signal()
    """The user changed the text of a field."""

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.original: RiserSpec | None = None
        """The record that the fields were filled from, for its exact values."""
        self.sleeve_id: str | None = None
        self.sources: tuple[SourceRef, ...] = ()
        self.axis_from: MoldOrientation | None = None
        """The mold top that the axis was filled in from."""
        self.heading = QLabel(self)
        font = self.heading.font()
        font.setBold(True)
        self.heading.setFont(font)
        self.delete_button = QPushButton(self)
        top = QHBoxLayout()
        top.addWidget(self.heading, 1)
        top.addWidget(self.delete_button)

        self.id = TextEntry(self)
        self.kind = ChoiceEntry(self, get_args(RiserKind))
        self.body_d, self.body_h, self.neck_d, self.neck_h = (NumberEntry(self) for _ in range(4))
        self.base = tuple(NumberEntry(self, allowed=Allowed.ANY) for _ in _COMPONENTS)
        self.axis = tuple(NumberEntry(self, allowed=Allowed.ANY) for _ in _COMPONENTS)
        self.id_line = _Line(self, self.id, self.kind)
        self.body_line = _Line(self, self.body_d, self.body_h)
        self.neck_line = _Line(self, self.neck_d, self.neck_h, caption=True)
        self.base_line = _Line(self, *self.base, caption=True)
        self.axis_line = _Line(self, *self.axis, caption=True)
        self.lines = (
            self.id_line,
            self.body_line,
            self.neck_line,
            self.base_line,
            self.axis_line,
        )
        self.place_button = QPushButton(self)
        self.place_button.setCheckable(True)
        self.place_button.hide()
        self.place_note = self._note()
        self.axis_note = self._note()
        self.kept_note = self._note()
        """What the file holds about the riser that has no field."""
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addLayout(top)
        for line in self.lines:
            layout.addWidget(line)
            if line is self.base_line:
                layout.addWidget(self.place_button)
                layout.addWidget(self.place_note)
        layout.addWidget(self.axis_note)
        layout.addWidget(self.kept_note)
        self.entries = tuple(entry for line in self.lines for entry in line.entries)
        for entry in self.entries:
            entry.changed.connect(self.changed)
            if isinstance(entry, TextEntry):
                entry.edited.connect(self.edited)

    def _note(self) -> QLabel:
        label = QLabel(self)
        label.setTextFormat(Qt.TextFormat.PlainText)
        label.setWordWrap(True)
        label.hide()
        return label

    @property
    def number_entries(self) -> Iterator[NumberEntry]:
        return (entry for entry in self.entries if isinstance(entry, NumberEntry))

    def entries_of(self, message: RiserRowMessage) -> tuple[Entry, ...]:
        """The fields that ``message`` is about."""
        vector = {"base_mm": self.base, "axis": self.axis}.get(message.field)
        if vector is not None:
            named = zip(_COMPONENTS, vector, strict=True)
            wrong = tuple(entry for name, entry in named if name in message.components)
            return wrong or vector
        fields: dict[str, Entry] = {
            "id": self.id,
            "kind": self.kind,
            "body_d_mm": self.body_d,
            "body_h_mm": self.body_h,
            "neck_d_mm": self.neck_d,
            "neck_h_mm": self.neck_h,
        }
        # What has no field, such as the sleeve, is named at the top of the riser.
        return (fields.get(message.field, self.id),)

    def row(self) -> RiserRow:
        """The values of the fields; ``None`` for an empty field and for one with no number."""
        base_x, base_y, base_z = (entry.value for entry in self.base)
        axis_x, axis_y, axis_z = (entry.value for entry in self.axis)
        return RiserRow(
            id=self.id.edit.text().strip(),
            kind=self.kind.choice or "",
            body_d_mm=self.body_d.value,
            body_h_mm=self.body_h.value,
            neck_d_mm=self.neck_d.value,
            neck_h_mm=self.neck_h.value,
            base_mm=(base_x, base_y, base_z),
            axis=(axis_x, axis_y, axis_z),
            sleeve_id=self.sleeve_id,
            sources=self.sources,
        )

    def show_spec(self, spec: RiserSpec, decimal_point: str) -> None:
        """Fill the fields with ``spec``."""
        row = row_from_spec(spec)
        self.original = spec
        self.sleeve_id, self.sources = row.sleeve_id, row.sources
        self.id.edit.setText(row.id)
        self.kind.set_choice(row.kind)
        self.body_d.set_value(row.body_d_mm, decimal_point)
        self.body_h.set_value(row.body_h_mm, decimal_point)
        self.neck_d.set_value(row.neck_d_mm, decimal_point)
        self.neck_h.set_value(row.neck_h_mm, decimal_point)
        for entry, value in zip((*self.base, *self.axis), (*row.base_mm, *row.axis), strict=True):
            entry.set_value(value, decimal_point)

    def show_placement(self, placement: RiserPlacement, decimal_point: str) -> None:
        """Fill the base point and the axis with ``placement``."""
        base_mm = tuple(map(m_to_mm, placement.base_m))
        for entry, value in zip((*self.base, *self.axis), (*base_mm, *placement.axis), strict=True):
            entry.set_value(value, decimal_point)

    def base_point_m(self) -> _Point | None:
        """The base point in meters, or ``None`` while a coordinate is missing or wrong."""
        x, y, z = (entry.value for entry in self.base)
        if x is None or y is None or z is None or not all(map(math.isfinite, (x, y, z))):
            return None
        return mm_to_m(x), mm_to_m(y), mm_to_m(z)

    def show_selected(self, selected: bool) -> None:
        """Highlight the heading of the selected riser."""
        role = QPalette.ColorRole
        self.heading.setAutoFillBackground(selected)
        self.heading.setBackgroundRole(role.Highlight if selected else role.NoRole)
        self.heading.setForegroundRole(role.HighlightedText if selected else role.NoRole)

    def show_placing(self, *, available: bool, active: bool) -> None:
        """Show whether the riser can be placed in the 3D view, and whether that is going on."""
        self.place_button.setVisible(available)
        self.place_button.setChecked(active)
        self.place_note.setVisible(available and active)
        # A screen reader gets the note with the button.
        self.place_button.setAccessibleDescription(self.place_note.text() if active else "")

    def take_axis(self, mold_top: MoldOrientation, decimal_point: str) -> None:
        """Fill the axis with the direction of the mold top."""
        self.axis_from = mold_top
        for entry, value in zip(self.axis, mold_top.up, strict=True):
            entry.set_value(value, decimal_point)

    def show_unit_axis(self, decimal_point: str) -> None:
        """Show the axis as the unit vector of the record, if it is valid and has another length."""
        x, y, z = (entry.value for entry in self.axis)
        unit = unit_axis((x, y, z))
        if unit is not None and unit != (x, y, z):
            for entry, value in zip(self.axis, unit, strict=True):
                entry.set_value(value, decimal_point)

    @property
    def has_axis_of_mold_top(self) -> bool:
        """Whether the axis is still the direction that :meth:`take_axis` filled in."""
        source = self.axis_from
        return source is not None and tuple(entry.value for entry in self.axis) == source.up

    def state(self) -> object:
        """Everything entered, to tell whether it was saved."""
        return tuple(entry.state() for entry in self.entries), self.sleeve_id, self.sources


class RiserPanel(QDockWidget):
    """Dock widget to enter, open and save the risers of the casting.

    The window asks :meth:`maybe_save_changes` before it closes or shows another casting: closing
    the panel only hides it, and the risers stay. Every user-visible string is set in
    :meth:`retranslate_ui` and in :meth:`_refresh`.
    """

    risers_changed = Signal()
    """:meth:`riser_specs` gives other risers than before."""
    drawing_changed = Signal()
    """What the 3D view shows of the risers is not the same as before."""
    placing_requested = Signal(int, bool)
    """The user wants to start or to stop placing the riser with this index in the 3D view."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("riserPanel")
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
        self._specs: tuple[RiserSpec, ...] = ()
        self._specs_by_riser: tuple[RiserSpec | None, ...] = ()
        self._drawing: object = ((), (), None)
        self._selected: _RiserForm | None = None
        self._can_place = False
        self._placing = False
        self._wrong: dict[int, list[Entry]] = {}
        """The fields that are missing or wrong, by the index of their riser."""
        self.forms: list[_RiserForm] = []
        self.decimal_point: Callable[[], str] = lambda: C_DECIMAL_POINT
        """Decimal separator of the UI language (set by the window); a dot by default."""
        self.project_path: Callable[[], Path | None] = lambda: None
        """The file of the open project (set by the window), which a save must not replace."""
        # The widths depend on the font, which the fields get after the panel, and on the texts:
        # Qt lays the fields out anew only after the change.
        self._width_timer = self._timer(self._fit_width)
        self._focus_timer = self._timer(self._show_focused)
        # Qt tells that a field was left before the next one has the focus.
        self._axis_timer = self._timer(self._show_left_axes)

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
        self._forms_layout = QVBoxLayout()
        self._body_layout.addLayout(self._forms_layout)
        self.add_button = QPushButton(body)
        self._body_layout.addWidget(self.add_button)
        self._body_layout.addStretch(1)
        self.scroll_area = set_scrollable_body(self, body)
        self.scroll_area.prefers_minimum_width = True
        self.open_button.clicked.connect(self.open_dialog)
        self.save_button.clicked.connect(self.save_dialog)
        self.add_button.clicked.connect(self.add_riser)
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

    # -- the risers --------------------------------------------------------------------

    def riser_specs(self) -> tuple[RiserSpec, ...]:
        """The records of the valid risers, in the order of the panel.

        A riser is left out while a value of it is missing or wrong, or while a riser before it has
        the same id. :attr:`is_complete` tells whether that is so for any.
        """
        return self._specs

    @property
    def specs_by_riser(self) -> tuple[RiserSpec | None, ...]:
        """As :meth:`riser_specs`, with ``None`` in the place of every riser that is left out."""
        return self._specs_by_riser

    @property
    def base_points_m(self) -> tuple[_Point | None, ...]:
        """The base point of every riser, also of one that is not valid, or ``None``."""
        return tuple(
            form.base_point_m() if spec is None else spec.placement.base_m
            for form, spec in zip(self.forms, self._specs_by_riser, strict=True)
        )

    @property
    def is_complete(self) -> bool:
        """Whether every riser of the panel is valid."""
        return not self._wrong

    @property
    def path(self) -> Path | None:
        """The file the risers were opened from or saved to last, or ``None``."""
        return self._path

    @property
    def is_modified(self) -> bool:
        """Whether the risers are not the ones of the file, or are in no file."""
        return self._state() != self._saved_state or self._changed_outside

    def add_riser(self) -> None:
        """Add a riser with a free id and, if the project has a mold top, its direction as axis."""
        form = self._add_new_form()
        self._on_forms_changed()
        form.body_d.editor.setFocus()

    def add_sized_risers(
        self, risers: Sequence[tuple[float, float, RiserPlacement | None]]
    ) -> list[QWidget]:
        """Add a riser as :meth:`add_riser` for each of ``risers``.

        Each has a body diameter and a height, in meters, and a base point with an axis if it has a
        place. Everything else is left for the user. The focus goes to the first value to enter.
        Return the forms, which are among :attr:`forms` as long as the user does not delete them.
        """
        added = []
        for diameter_m, height_m, placement in risers:
            form = self._add_new_form()
            self._loading = True
            try:
                form.body_d.set_value(m_to_mm(diameter_m), self.decimal_point())
                form.body_h.set_value(m_to_mm(height_m), self.decimal_point())
                if placement is not None:
                    form.show_placement(placement, self.decimal_point())
            finally:
                self._loading = False
            added.append(form)
        self._on_forms_changed()
        if added:
            added[0].kind.editor.setFocus()
        return list(added)

    def _add_new_form(self) -> _RiserForm:
        """The form of a new riser with a free id and the axis of the mold top."""
        form = self._add_form()
        self._loading = True
        try:
            form.id.edit.setText(self._free_id())
            if self._mold_top is not None:
                form.take_axis(self._mold_top, self.decimal_point())
        finally:
            self._loading = False
        return form

    def _free_id(self) -> str:
        used = {form.id.edit.text().strip() for form in self.forms}
        ids = (_NEW_ID.format(number=number) for number in itertools.count(1))
        return next(riser_id for riser_id in ids if riser_id not in used)

    def delete_riser(self, index: int) -> None:
        """Delete the riser at ``index``."""
        form = self.forms[index]
        # Before the form goes, or the focus lands wherever Qt puts it: on the riser that takes its
        # place, or on the one before it.
        others = self.forms[index + 1 :] or self.forms[:index][-1:]
        (others[0].id.editor if others else self.add_button).setFocus()
        self._remove_form(form)
        self._on_forms_changed()

    # -- the risers in the 3D view -------------------------------------------------------

    @property
    def selected_index(self) -> int | None:
        """Index of the selected riser, or ``None``."""
        return None if self._selected is None else self.forms.index(self._selected)

    def select_riser(self, index: int) -> None:
        """Select the riser at ``index`` and scroll to it; the focus stays."""
        form = self.forms[index]
        if form is not self._selected:
            self._selected = form
            self._show_placing()
            self._tell_drawing()
            self.scroll_area.ensureWidgetVisible(form.heading)
            # Last: in a low window, where not both fit, the button that ends the placing counts.
            self.scroll_area.ensureWidgetVisible(form.place_button)

    def set_base_point(self, index: int, point_m: _Point) -> None:
        """Enter ``point_m``, in meters, as the base point of the riser at ``index``."""
        self._loading = True
        try:
            for entry, value_m in zip(self.forms[index].base, point_m, strict=True):
                entry.set_value(m_to_mm(value_m), self.decimal_point())
        finally:
            self._loading = False
        self._refresh()

    def set_placing_state(self, *, available: bool, active: bool) -> None:
        """Show whether risers can be placed in the 3D view, and whether the selected one is."""
        self._can_place, self._placing = available, active
        self._show_placing()

    def _show_placing(self) -> None:
        for form in self.forms:
            selected = form is self._selected
            form.show_selected(selected)
            form.show_placing(available=self._can_place, active=self._placing and selected)

    def _tell_drawing(self) -> None:
        """Tell when the 3D view has to show something else."""
        drawing = self.base_points_m, self._specs_by_riser, self.selected_index
        if drawing != self._drawing:
            self._drawing = drawing
            self.drawing_changed.emit()

    def set_mold_top(self, mold_top: MoldOrientation | None) -> None:
        """Take the mold top of the project for new risers; no axis that is there changes."""
        if mold_top != self._mold_top:
            self._mold_top = mold_top
            self._refresh()

    def set_editable(self, editable: bool) -> None:
        """Allow changes, or not while a job runs that ends with another casting."""
        body = self.scroll_area.widget()
        if body is not None:
            body.setEnabled(editable)

    def clear(self) -> None:
        """Delete every riser and forget the file, without a question about unsaved changes."""
        self._show_specs(())
        self._path = None
        self._file_bytes = None
        self._changed_outside = False
        self._saved_state = self._state()
        self._refresh()

    def _add_form(self) -> _RiserForm:
        form = _RiserForm(self)
        self._forms_layout.addWidget(form)
        self.forms.append(form)
        form.changed.connect(self._on_changed)
        form.edited.connect(self._focus_timer.start)
        for entry in form.axis:
            entry.edit.editingFinished.connect(self._axis_timer.start)
            entry.edit.returnPressed.connect(self._show_unit_axes)
        form.delete_button.clicked.connect(lambda: self.delete_riser(self.forms.index(form)))
        form.place_button.clicked.connect(
            lambda on: self.placing_requested.emit(self.forms.index(form), on)
        )
        form.show_placing(available=self._can_place, active=False)
        return form

    def _remove_form(self, form: _RiserForm) -> None:
        self.forms.remove(form)
        if form is self._selected:
            self._selected = None
        self._forms_layout.removeWidget(form)
        form.hide()
        form.deleteLater()

    def _show_specs(self, specs: Sequence[RiserSpec]) -> None:
        self._loading = True
        try:
            for form in list(self.forms):
                self._remove_form(form)
            for spec in specs:
                self._add_form().show_spec(spec, self.decimal_point())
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

    def _show_left_axes(self) -> None:
        """Show the unit vector of every axis that the user is not typing in."""
        focused = self.focusWidget()
        self._show_unit_axes(
            except_for=next(
                (f for f in self.forms if any(entry.edit is focused for entry in f.axis)), None
            )
        )

    def _show_unit_axes(self, except_for: _RiserForm | None = None) -> None:
        self._loading = True
        try:
            for form in self.forms:
                if form is not except_for:
                    form.show_unit_axis(self.decimal_point())
        finally:
            self._loading = False
        self._refresh()

    def entered(self) -> object:
        """Everything entered, equal for equal inputs: tells whether something was typed since."""
        return self._state()

    def _state(self) -> object:
        return tuple(form.state() for form in self.forms)

    # -- layout ------------------------------------------------------------------------

    def _set_tab_order(self) -> None:
        """Let Tab follow the panel down: Qt puts a new riser after everything else."""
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
        """Check the risers, show what is wrong with them, and tell when the valid ones changed."""
        duplicates = duplicate_id_messages([form.id.edit.text().strip() for form in self.forms])
        specs: list[RiserSpec | None] = []
        self._wrong = {}
        for index, form in enumerate(self.forms):
            checked = spec_from_row(form.row(), form.original)
            messages = checked if isinstance(checked, list) else []
            duplicate = duplicates.get(index)
            if duplicate is not None and all(message.field != "id" for message in messages):
                messages = [duplicate, *messages]
            problems = self._problems(form, messages)
            if problems:
                self._wrong[index] = [entry for entry in form.entries if entry in problems]
            specs.append(checked if isinstance(checked, RiserSpec) and not problems else None)
            axis_note = self._axis_note(form)
            form.axis_note.setText(axis_note)
            form.axis_note.setVisible(bool(axis_note))
            notes: dict[Entry, str] = {
                entry: note for entry in form.number_entries if (note := self._reading_note(entry))
            }
            for line in form.lines:
                line.show_messages(problems, notes, axis_note if line is form.axis_line else "")
        self.file_label.set_full_text(self.file_text())
        self.status_label.setText(self.status_text())
        self._width_timer.start()
        self._specs_by_riser = tuple(specs)
        valid = tuple(spec for spec in specs if spec is not None)
        if valid != self._specs:
            self._specs = valid
            self.risers_changed.emit()
        self._tell_drawing()

    def _problems(self, form: _RiserForm, messages: Sequence[RiserRowMessage]) -> dict[Entry, str]:
        """The fields of ``form`` that are missing or wrong, each with a sentence that says why."""
        no_number = self.tr(
            "Not a number. Type digits with a comma or a dot as the decimal separator, and "
            "no blanks."
        )
        problems: dict[Entry, str] = {
            entry: no_number
            for entry in form.number_entries
            if not entry.is_blank and entry.value is None
        }
        for message in messages:
            # The row has nothing for a text that is no number, so the message calls it missing.
            entries = [entry for entry in form.entries_of(message) if entry not in problems]
            if not entries:
                continue
            values = dict(message.values)
            if message.problem is RiserProblem.MISSING_COMPONENTS:
                values["components"] = ", ".join(entry.label.text() for entry in entries)
            text = self._message_text(message, values)
            problems |= dict.fromkeys(entries, text)
        return problems

    def _message_text(self, message: RiserRowMessage, values: dict[str, str]) -> str:
        """``message`` of :mod:`mrfoundry.app.riser_rows` in the UI language."""
        names = {
            "kind": self.tr("kind"),
            "body_d_mm": self.tr("body diameter"),
            "body_h_mm": self.tr("body height"),
            "neck_d_mm": self.tr("neck diameter"),
            "neck_h_mm": self.tr("neck height"),
            "base_mm": self.tr("base point"),
            "axis": self.tr("axis"),
        }
        values["field"] = names.get(message.field, message.field)
        values["filled"] = names["neck_h_mm" if message.field == "neck_d_mm" else "neck_d_mm"]
        if "value" in values:
            values["value"] = localize_number(values["value"], self.decimal_point())
        match message.problem:
            case RiserProblem.MISSING:
                text = self.tr("The {field} is missing.")
            case RiserProblem.MISSING_COMPONENTS:
                text = self.tr("Missing from the {field}: {components}.")
            case RiserProblem.BAD_ID:
                text = self.tr(
                    "The id {id} must start with a lowercase letter and contain only lowercase "
                    "letters, digits and underscores."
                )
            case RiserProblem.DUPLICATE_ID:
                text = self.tr(
                    "The id {id} is also the id of riser {other}: every riser needs an id of its "
                    "own."
                )
            case RiserProblem.BAD_KIND:
                text = self.tr("The kind {kind} must be 'open' or 'blind'.")
            case RiserProblem.NOT_FINITE:
                text = self.tr("The {field} must be a finite number of millimeters, got {value}.")
            case RiserProblem.NOT_POSITIVE:
                text = self.tr("The {field} must be greater than 0 mm, got {value} mm.")
            case RiserProblem.HALF_NECK:
                text = self.tr(
                    "The {field} is empty but the {filled} is not: fill both for a neck, or leave "
                    "both empty for no neck."
                )
            case RiserProblem.NOT_FINITE_COMPONENTS:
                text = self.tr("{components} of the {field} must be a finite number.")
            case RiserProblem.ZERO_AXIS:
                text = self.tr("The riser axis must not be the zero vector.")
            case RiserProblem.OTHER:
                text = self.tr("The reason, in English: {reason}")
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

    def _axis_note(self, form: _RiserForm) -> str:
        """Where the axis comes from, or why a new riser has none."""
        if form.has_axis_of_mold_top and form.axis_from is not None:
            point = self.decimal_point()
            taken = mold_top_label(form.axis_from, point)
            if self._mold_top == form.axis_from:
                return self.tr("The axis is the mold top of the project: {direction}.").format(
                    direction=taken
                )
            if self._mold_top is None:
                return self.tr(
                    "The axis was taken from the mold top {direction}, which the project no longer "
                    "has. Check the axis."
                ).format(direction=taken)
            return self.tr(
                "The axis was taken from the mold top {direction}, but the mold top is now {now}. "
                "Check the axis."
            ).format(direction=taken, now=mold_top_label(self._mold_top, point))
        if self._mold_top is None and all(entry.is_blank for entry in form.axis):
            return self.tr("The axis is empty because no mold top is chosen.")
        return ""

    # -- files -------------------------------------------------------------------------

    def _file_filter(self) -> str:
        return self.tr("Risers (*{suffix})").format(suffix=_FILE_SUFFIX)

    def open_dialog(self) -> bool:
        """Let the user choose a file and open it; return whether it was opened."""
        chosen, _filter = QFileDialog.getOpenFileName(
            self,
            self.tr("Open risers"),
            "" if self._path is None else str(self._path),
            ";;".join((self._file_filter(), self.tr("All files (*)"))),
        )
        return bool(chosen) and self.open_file(Path(chosen))

    def open_file(self, path: Path) -> bool:
        """Show the risers of the file ``path`` instead of these; return whether that was done.

        Unsaved changes are offered for saving first. A file with an error leaves the panel as it
        was, and a message says what is wrong with it.
        """
        # Before the file is read: the user may save the changes to this very file.
        if not self.maybe_save_changes():
            return False
        # Read before the risers: a change in between leads to a question too many, not to a loss.
        file_bytes = present_bytes(path)
        try:
            specs = read_riser_file(path)
        except RiserFileError as error:
            _log.warning("cannot open risers: %s", error)
            unchanged = self.tr("{name} was not opened. The risers in the panel did not change.")
            self._show_error(
                self.tr("Cannot open risers"),
                f"{unchanged.format(name=path.name)}\n\n{self._english_text(error.message)}",
            )
            return False
        self._show_specs(specs)
        self._path = path
        self._file_bytes = file_bytes
        self._changed_outside = False
        self._saved_state = self._state()
        self._refresh()
        return True

    def save_dialog(self) -> bool:
        """Let the user choose a file and save the risers to it; return whether that was done."""
        if not self._can_save():
            return False
        chosen, _filter = QFileDialog.getSaveFileName(
            self,
            self.tr("Save risers"),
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
        """Save the risers to ``path``, replacing it; return whether that was done.

        Nothing is written without a riser or with one that is not complete, and a message says so.
        The user is asked first when another program changed the file of the panel, and may then
        choose another file. The file of the open project and a name that ends in ``.mrcast`` are
        refused with a message, also through a link.
        """
        return self._save(path, ask_if_exists=False)

    def _save(self, path: Path, *, ask_if_exists: bool) -> bool:
        """As :meth:`save_file`; with ``ask_if_exists`` every existing file needs a question."""
        if not self._can_save():
            return False
        specs, state = self._specs, self._state()
        content = riser_file_text(specs).encode("utf-8", "surrogatepass")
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
            write_riser_file(path, specs)
        except RiserFileError as error:
            _log.warning("cannot save risers: %s", error)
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
            _log.warning("cannot save risers: %s may be the open project (%r)", path, error)
            self._show_not_saved(path, describe_error(error))
            return True
        if leads_to_project_name(path):
            _log.warning("cannot save risers: %s leads to the name of a project", path)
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
        """Whether the list is complete; if not, say so and go to the first field to correct."""
        self._show_unit_axes()  # the file holds these
        if self.forms and not self._wrong:
            return True
        self._note_lost_file()
        title = self.tr("Cannot save risers")
        if not self.forms:
            self._show_error(title, self.tr("There is no riser to save."))
            return False
        first = next(iter(self._wrong.values()))[0]
        self._show_error(
            title,
            " ".join(
                (
                    self._wrong_text(),
                    self.tr("The list is saved only when every riser is complete."),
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
            "those changes with the risers in the panel."
        ).format(name=path.name)

    def _ask_about_loss(self, texts: Sequence[str]) -> Replace:
        """Ask whether to replace the file although something is lost; Cancel is the default."""
        consequence = self.tr("Cancel writes nothing and keeps the risers in the panel.")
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

        A list without a riser or with one that is not complete cannot be saved: then the question
        says so and offers only to discard the changes. ``False`` when the user cancels, or wants to
        save but the risers were not saved.
        """
        if not self.is_modified:
            return True
        buttons = QMessageBox.StandardButton
        title = self.tr("Unsaved changes")
        if not self.forms or self._wrong:
            reason = self._wrong_text() if self.forms else self.tr("There is no riser to save.")
            question = " ".join(
                (
                    self.tr("The risers have unsaved changes. They cannot be saved as they are."),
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
            self.tr("The risers have unsaved changes. Save them?"),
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
        """Count the risers as unsaved if, and only if, the file of the panel has not got them."""
        if self._path is not None:
            self._changed_outside = present_bytes(self._path) != self._file_bytes
            self._refresh()

    def _show_not_saved(self, path: Path, reason: str) -> None:
        self._note_lost_file()  # first: the message then stands beside "Unsaved changes"
        problem = self.tr("{name} was not saved.").format(name=path.name)
        self._show_error(self.tr("Cannot save risers"), f"{problem}\n\n{reason}")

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
        self.setWindowTitle(self.tr("Risers"))
        self.stored_label.setText(
            self.tr(
                "Not stored in the project: save the list to a file of its own. Enter the sizes, "
                "or take them from the panel Riser proposals; the program does not check the "
                "risers of this list."
            )
        )
        self.open_button.setText(self.tr("Open..."))
        self.save_button.setText(self.tr("Save..."))
        self.add_button.setText(self.tr("Add a riser"))
        self._retranslate_forms()
        self._show_placing()
        # The separator follows the language; the values do not change with it.
        self._loading = True
        try:
            for form in self.forms:
                for entry in form.number_entries:
                    entry.show_decimal_point(self.decimal_point())
        finally:
            self._loading = False
        self._refresh()

    def _retranslate_forms(self) -> None:
        kinds = {"open": self.tr("open"), "blind": self.tr("blind")}
        for number, form in enumerate(self.forms, start=1):
            riser = self.tr("Riser {number}").format(number=number)
            form.heading.setText(riser)
            form.delete_button.setText(self.tr("Delete"))
            form.delete_button.setAccessibleName(
                self.tr("Delete riser {number}").format(number=number)
            )
            form.place_button.setText(self.tr("Place in the 3D view"))
            form.place_button.setAccessibleName(
                self.tr("Place riser {number} in the 3D view").format(number=number)
            )
            form.place_note.setText(
                self.tr(
                    "Click on the casting to set the base point of this riser. Drag a riser to "
                    "move it, or click another one to place that. Esc ends the placing."
                )
            )
            form.id.set_label(self.tr("Id"), riser)
            form.kind.set_label(self.tr("Kind"), riser)
            form.kind.set_texts(self.tr("(not chosen)"), lambda kind: kinds[kind])
            form.body_d.set_label(self.tr("Body diameter (mm)"), riser)
            form.body_h.set_label(self.tr("Body height (mm)"), riser)
            form.neck_d.set_label(self.tr("Neck diameter (mm)"), riser)
            form.neck_h.set_label(self.tr("Neck height (mm)"), riser)
            form.neck_line.caption.setText(self.tr("Neck: both values, or none for no neck"))
            base = self.tr("Base point on the casting (mm)")
            axis = self.tr("Axis from the casting into the riser")
            for line, caption in ((form.base_line, base), (form.axis_line, axis)):
                line.caption.setText(caption)
                for name, entry in zip(_COMPONENTS, line.entries, strict=True):
                    entry.set_label(name, f"{riser}, {caption}")
            kept = self._kept_text(form)
            form.kept_note.setText(_breakable(kept, form.kept_note))
            form.kept_note.setVisible(bool(kept))

    def _kept_text(self, form: _RiserForm) -> str:
        """What the file says about the riser that the panel keeps but does not edit."""
        lines = []
        if form.sleeve_id is not None:
            lines.append(
                self.tr("Sleeve, kept from the file: {sleeve}").format(sleeve=form.sleeve_id)
            )
        if form.sources:
            keys = ", ".join(f"{source.bibtex_key} ({source.page})" for source in form.sources)
            lines.append(
                self.tr("Sources, kept from the file also when you change a size: {keys}").format(
                    keys=keys
                )
            )
        return "\n".join(lines)

    def file_text(self) -> str:
        """Return the file of the risers and whether something is not saved."""
        if self._path is None:
            name = self.tr("File: none yet")
        else:
            name = self.tr("File: {name}").format(name=self._path.name)
        if not self.is_modified:
            return name
        unsaved = self.tr("Unsaved changes")
        return f"{name}\n{unsaved}"

    def status_text(self) -> str:
        """Return how many risers there are, and which of them are not complete."""
        if not self.forms:
            return self.tr("There is no riser yet.")
        count = self.tr("Risers: {count}.").format(count=len(self.forms))
        rest = self._wrong_text() if self._wrong else self.tr("No value is missing or wrong.")
        return f"{count} {rest}"

    def _wrong_text(self) -> str:
        numbers = ", ".join(str(index + 1) for index in self._wrong)
        return self.tr("Risers with a missing or wrong value: {numbers}.").format(numbers=numbers)
