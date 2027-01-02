"""Dock widget with the chills beside the casting: blocks and cylinders.

:class:`ChillPanel` lets the engineer enter the chills, one
:class:`~mrfoundry.app.chill_form.ChillForm` for each, and opens and saves them as the JSON file of
:mod:`mrfoundry.app.chill_file`. Lengths are entered in mm and angles in degrees.

No size and no material has a default, and none is proposed: what is missing is named. A new chill
only has a name of its own and, for a block, the turn 0. The material is the ID that the inputs of a
simulation use; whether the foundry profile has it is checked there.

What others take from here
--------------------------

:meth:`ChillPanel.chills` gives the records of the complete chills, and
:attr:`ChillPanel.chills_changed` says when they became others. A chill whose name another one has
is not complete. The window draws the chills from :attr:`ChillPanel.contacts_m` and
:attr:`ChillPanel.shapes` whenever :attr:`ChillPanel.drawing_changed` says so. A chill so far from
the casting that the 3D view could not show both has no shape there, and its fields say so.

Placing with the mouse
----------------------

Every chill has a button that asks to place it in the 3D view
(:attr:`ChillPanel.placing_requested`). The window starts the pick mode and says so with
:meth:`ChillPanel.set_placing_state`. The place comes back through :meth:`ChillPanel.set_place`,
which fills in the middle of the contact face and the direction out of the metal as if they were
typed; a size is never filled in.

The panel does not check the contact with the casting: the simulation does. Where the mouse put a
chill, it says so if the surface is known to bend under the contact face.

Saving
------

Only complete chills are saved, so that no file lacks a chill that the panel shows. As the panel
"Risers", this one asks before it replaces what another program changed in its file, and never
writes to a project.
"""

from __future__ import annotations

import itertools
import logging
from collections import Counter
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Final

import numpy as np
from numpy.typing import NDArray
from PySide6.QtCore import QCoreApplication, QEvent, Qt, QTimer, Signal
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

from mrfoundry.app.chill_file import (
    ChillFileError,
    chill_file_text,
    read_chill_file,
    write_chill_file,
)
from mrfoundry.app.chill_form import COMPONENTS, ChillForm
from mrfoundry.app.chill_geometry import ChillShape, ContactPlace, reaches_bend
from mrfoundry.app.chill_record import SHAPES, Chill, Chills, ChillShapeName
from mrfoundry.app.error_texts import describe_error, plain_box_text
from mrfoundry.app.file_suffix import file_suffix
from mrfoundry.app.gating_part_geometry import SAME_POINT_M, PartError, PartProblem
from mrfoundry.app.gating_part_record import Vector3
from mrfoundry.app.gating_parts_panel import FARTHEST_DIAGONALS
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
from mrfoundry.app.riser_panel import _breakable, _Line
from mrfoundry.app.side_panel import (
    SelectableLabel,
    WrapAnywhereLabel,
    fit_width_to_body,
    set_scrollable_body,
)
from mrfoundry.core.units import format_significant, m_to_mm
from mrfoundry.geometry import SurfaceMesh

__all__ = ["ChillPanel"]

_log = logging.getLogger(__name__)

_PANEL_MIN_WIDTH_PX = 320
_WRAP_WIDTH_PX = 260
"""A word wider than this, such as a file name, breaks at any character."""
_FILE_SUFFIX = ".json"
_NEW_NAME = "chill_{number}"
_BEND_DIGITS: Final = 3
"""Significant digits of the distance to a bend of the surface."""


class ChillPanel(QDockWidget):
    """Dock widget to enter, open and save the chills of a casting.

    The window asks :meth:`maybe_save_changes` before it closes or shows another casting: closing
    the panel only hides it, and the chills stay. Every user-visible string is set in
    :meth:`retranslate_ui` and in :meth:`_refresh`.
    """

    chills_changed = Signal()
    """:meth:`chills` gives something else than before."""
    drawing_changed = Signal()
    """:attr:`contacts_m`, :attr:`shapes` or :attr:`selected_index` is not the same as before."""
    placing_requested = Signal(int, bool)
    """The user wants to start or to stop placing the chill with this index in the 3D view."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("chillPanel")
        self.setAllowedAreas(
            Qt.DockWidgetArea.LeftDockWidgetArea | Qt.DockWidgetArea.RightDockWidgetArea
        )
        self._path: Path | None = None
        self._file_bytes: bytes | Unreadable | None = None
        """The content of the file when it was opened or saved last."""
        self._changed_outside = False
        """Whether the file was found to have another content than the panel knows."""
        self._loading = False
        self._surface: SurfaceMesh | None = None
        self._casting: tuple[NDArray[np.float64], float] | None = None
        """The center and the diagonal of the casting, in meters."""
        self._chills = Chills()
        self._shapes: tuple[ChillShape | None, ...] = ()
        self._drawing: object = ((), (), None)
        """What :attr:`drawing_changed` was sent for last."""
        self._wrong: dict[int, list[Entry]] = {}
        """The fields that are missing or wrong, by the index of their chill."""
        self.forms: list[ChillForm] = []
        self._selected: ChillForm | None = None
        """The chill that was placed last, or is being placed."""
        self._can_place = False
        self._placing = False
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
        self._forms_layout = QVBoxLayout()
        self._body_layout.addLayout(self._forms_layout)
        self.add_buttons = {kind: QPushButton(body) for kind in SHAPES}
        adding = QHBoxLayout()
        for kind, button in self.add_buttons.items():
            adding.addWidget(button)
            button.clicked.connect(lambda _checked=False, kind=kind: self.add_chill(kind))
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

    # -- the chills --------------------------------------------------------------------

    def chills(self) -> Chills:
        """The records of the complete chills; :attr:`is_complete` tells whether that is all."""
        return self._chills

    @property
    def is_complete(self) -> bool:
        """Whether every chill of the panel is complete and can exist."""
        return not self._wrong

    @property
    def path(self) -> Path | None:
        """The file the chills were opened from or saved to last, or ``None``."""
        return self._path

    @property
    def is_modified(self) -> bool:
        """Whether the chills are not the ones of the file, or are in no file."""
        return self._state() != self._saved_state or self._changed_outside

    def add_chill(self, kind: ChillShapeName) -> None:
        """Add a chill without sizes, material and place."""
        names = {form.name.edit.text().strip() for form in self.forms}
        numbered = (_NEW_NAME.format(number=number) for number in itertools.count(1))
        self._loading = True
        try:
            form = self._add_form(kind)
            form.name.edit.setText(next(name for name in numbered if name not in names))
            if kind == "block":
                form.numbers["turn_rad"][0].set_value(0.0, self.decimal_point())
        finally:
            self._loading = False
        self._on_forms_changed()
        form.material.editor.setFocus()

    def delete_chill(self, index: int) -> None:
        """Delete the chill at ``index`` of :attr:`forms`; the chills after it move up."""
        form = self.forms[index]
        # Before the form goes, or the focus lands wherever Qt puts it.
        others = self.forms[index + 1 :] or self.forms[:index][-1:]
        focus = others[0].name.editor if others else self.add_buttons[form.kind]
        focus.setFocus()
        self._remove_form(form)
        self._on_forms_changed()

    # -- the 3D view -------------------------------------------------------------------

    @property
    def contacts_m(self) -> tuple[Vector3 | None, ...]:
        """The middle of the contact face of every chill, or ``None`` where it is not entered."""
        return tuple(form.contact_point_m() for form in self.forms)

    @property
    def shapes(self) -> tuple[ChillShape | None, ...]:
        """The shape of every chill, or ``None`` for one that is not complete or is too far."""
        return self._shapes

    @property
    def selected_index(self) -> int | None:
        """Index in :attr:`forms` of the chill that a click in the 3D view is for, or ``None``."""
        return None if self._selected is None else self.forms.index(self._selected)

    def select_chill(self, index: int) -> None:
        """Choose the chill that is placed and scroll to it; the focus stays."""
        form = self.forms[index]
        if form is self._selected:
            return
        self._selected = form
        self._refresh()
        self.scroll_area.ensureWidgetVisible(form.heading)
        # Last: in a low window, where not both fit, the button that ends the placing counts.
        self.scroll_area.ensureWidgetVisible(form.place_button)

    def set_placing_state(self, *, available: bool, active: bool) -> None:
        """Show whether chills can be placed in the 3D view, and whether the selected one is."""
        if (available, active) != (self._can_place, self._placing):
            self._can_place, self._placing = available, active
            self._show_placing()

    def set_place(self, index: int, place: ContactPlace) -> None:
        """Put the contact face of the chill at ``index`` on ``place``."""
        self._loading = True
        try:
            self.forms[index].set_place(place, self.decimal_point())
        finally:
            self._loading = False
        self._refresh()

    def _show_placing(self) -> None:
        for form in self.forms:
            active = self._placing and form is self._selected
            form.show_placing(available=self._can_place, active=active)

    def set_casting(self, surface: SurfaceMesh | None) -> None:
        """Take the surface of the shown casting; it is measured only when it is another one."""
        if surface is self._surface:
            return
        self._surface = surface
        self._casting = (
            None if surface is None else (surface.bounds_m.mean(axis=0), surface.diagonal_m)
        )
        self._refresh()

    def set_editable(self, editable: bool) -> None:
        """Allow changes, or not while a job runs that ends with another casting."""
        body = self.scroll_area.widget()
        if body is not None:
            body.setEnabled(editable)

    # -- the forms ---------------------------------------------------------------------

    def clear(self) -> None:
        """Delete every chill and forget the file, without a question about unsaved changes."""
        self._show_chills(Chills())
        self._path = None
        self._file_bytes = None
        self._changed_outside = False
        self._saved_state = self._state()
        self._refresh()

    def _add_form(self, kind: ChillShapeName) -> ChillForm:
        form = ChillForm(self, kind)
        self._forms_layout.addWidget(form)
        self.forms.append(form)
        form.changed.connect(self._on_changed)
        form.edited.connect(self._focus_timer.start)
        form.delete_button.clicked.connect(lambda: self.delete_chill(self.forms.index(form)))
        form.place_button.clicked.connect(
            lambda on: self.placing_requested.emit(self.forms.index(form), on)
        )
        return form

    def _remove_form(self, form: ChillForm) -> None:
        self.forms.remove(form)
        if form is self._selected:
            self._selected = None
        self._forms_layout.removeWidget(form)
        form.hide()
        form.deleteLater()

    def _show_chills(self, chills: Chills) -> None:
        self._loading = True
        try:
            for form in list(self.forms):
                self._remove_form(form)
            for chill in chills.chills:
                self._add_form(chill.shape).show_chill(chill, self.decimal_point())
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
        """Check the chills, show what is wrong, and tell when the complete ones changed."""
        self._wrong = {}
        complete: list[Chill] = []
        shapes: list[ChillShape | None] = []
        names = Counter(form.name.edit.text().strip() for form in self.forms)
        for index, form in enumerate(self.forms):
            problems = self._problems(form, names)
            if problems:
                self._wrong[index] = [entry for entry in form.entries if entry in problems]
            chill = None if problems else form.chill()
            if chill is not None:
                complete.append(chill)
            # A chill with a name that another one has is drawn: its place and sizes are known.
            is_far = form.shape is not None and self._is_far(form)
            shapes.append(None if is_far else form.shape)
            self._show_messages(form, problems, is_far=is_far)
            form.heading.setText(_breakable(self._chill_text(form), form.heading))
        self.file_label.set_full_text(self.file_text())
        self.status_label.setText(_breakable(self.status_text(), self.status_label))
        self._width_timer.start()
        self._shapes = tuple(shapes)
        self._show_placing()
        chills = Chills(chills=tuple(complete))
        if chills != self._chills:
            self._chills = chills
            self.chills_changed.emit()
        drawing = self.contacts_m, self._shapes, self.selected_index
        if drawing != self._drawing:
            self._drawing = drawing
            self.drawing_changed.emit()

    def _is_far(self, form: ChillForm) -> bool:
        """Whether the 3D view could not show the chill together with the casting."""
        contact_m = form.contact_point_m()
        if self._casting is None or form.shape is None or contact_m is None:
            return False
        center_m, diagonal_m = self._casting
        corners_m = np.array(form.shape.corners_m) + np.array(contact_m)
        distances_m = np.linalg.norm(corners_m - center_m, axis=1)
        return float(distances_m.max()) > FARTHEST_DIAGONALS * diagonal_m

    def _show_messages(self, form: ChillForm, problems: dict[Entry, str], *, is_far: bool) -> None:
        notes: dict[Entry, str] = {
            entry: note for entry in form.entries if (note := self._reading_note(entry))
        }
        surface_note = self._surface_note(form)
        _show_note(form.surface_note, surface_note)
        _show_note(
            form.far_note,
            self.tr(
                "Not drawn: the chill reaches so far from the casting that the 3D view cannot show "
                "both. Check the numbers and the unit, mm."
            )
            if is_far
            else "",
        )
        for line in form.lines:
            beside = surface_note if line in (form.contact_line, form.out_line) else ""
            line.show_messages(problems, notes, beside)

    def _surface_note(self, form: ChillForm) -> str:
        """What is known about the surface under the contact face, if it matters."""
        place, chill = form.place, form.chill()
        if place is None or chill is None or form.shape is None or not reaches_bend(chill, place):
            return ""
        assert place.bend_m is not None  # reaches_bend
        distance = format_significant(m_to_mm(place.bend_m), _BEND_DIGITS)
        return self.tr(
            "The surface of the casting is not flat under the whole contact face: it bends at a "
            "distance of {distance} mm from the middle. There the chill leaves a gap or reaches "
            "into the metal. The simulation warns about gaps and overlaps."
        ).format(distance=localize_number(distance, self.decimal_point()))

    def _problems(self, form: ChillForm, names: Counter[str]) -> dict[Entry, str]:
        """The fields of ``form`` that are missing or wrong, each with a sentence that says why."""
        problems: dict[Entry, str] = {}
        for line in form.lines:
            blank = [entry for entry in line.entries if entry.is_blank]
            labels = ", ".join(entry.label.text() for entry in blank)
            problems |= dict.fromkeys(blank, self.tr("Missing: {fields}.").format(fields=labels))
        if names[form.name.edit.text().strip()] > 1 and not form.name.is_blank:
            problems[form.name] = self.tr("Another chill has the same name.")
        for entry in form.entries:
            if isinstance(entry, NumberEntry) and not entry.is_blank and entry.value is None:
                problems[entry] = self.tr(
                    "Not a number. Type digits with a comma or a dot as the decimal separator, and "
                    "no blanks."
                )
        for error in form.check():
            text = self._error_text(error)
            for entry in form.fields[error.fields[0]]:
                problems.setdefault(entry, text)
        return problems

    def _error_text(self, error: PartError) -> str:
        """Why a chill cannot exist, in the UI language."""
        values = {"field": self._field_text(error.fields[0])}
        match error.problem:
            case PartProblem.TOO_SMALL:
                text = self.tr("{field}: enter a number greater than {limit}.")
                limit = format_significant(m_to_mm(SAME_POINT_M))
                values["limit"] = localize_number(limit, self.decimal_point())
            case PartProblem.TOO_LARGE:
                text = self.tr("{field}: the number is too large. Check it and the unit, mm.")
            case PartProblem.ZERO_DIRECTION:
                text = self.tr("{field}: x, y and z must not all be 0.")
            case _:  # PartProblem.NOT_POSITIVE, the only other one of a chill
                text = self.tr("{field}: enter a number greater than 0.")
        return text.format(**values)

    def _reading_note(self, entry: Entry) -> str:
        """What a typed number was read as, if it could have a thousands separator."""
        reading = entry.other_reading if isinstance(entry, NumberEntry) else None
        if reading is None:
            return ""
        value, grouped = reading
        return self.tr(
            "Read as {value}. Type {grouped} without a separator if that is meant."
        ).format(value=localize_number(value, self.decimal_point()), grouped=grouped)

    # -- files -------------------------------------------------------------------------

    def _file_filter(self) -> str:
        return self.tr("Chills (*{suffix})").format(suffix=_FILE_SUFFIX)

    def open_dialog(self) -> bool:
        """Let the user choose a file and open it; return whether it was opened."""
        chosen, _filter = QFileDialog.getOpenFileName(
            self,
            self.tr("Open chills"),
            "" if self._path is None else str(self._path),
            ";;".join((self._file_filter(), self.tr("All files (*)"))),
        )
        return bool(chosen) and self.open_file(Path(chosen))

    def open_file(self, path: Path) -> bool:
        """Show the chills of the file ``path`` instead of these; return whether that was done.

        Unsaved changes are offered for saving first. A file with an error leaves the panel as it
        was, and a message says what is wrong with it.
        """
        # Before the file is read: the user may save the changes to this very file.
        if not self.maybe_save_changes():
            return False
        # Read before the chills: a change in between leads to a question too many, not to a loss.
        file_bytes = present_bytes(path)
        try:
            chills = read_chill_file(path)
        except ChillFileError as error:
            _log.warning("cannot open chills: %s", error)
            unchanged = self.tr("{name} was not opened. The chills in the panel did not change.")
            self._show_error(
                self.tr("Cannot open chills"),
                f"{unchanged.format(name=path.name)}\n\n{self._english_text(error.message)}",
            )
            return False
        self._show_chills(chills)
        self._path = path
        self._file_bytes = file_bytes
        self._changed_outside = False
        self._saved_state = self._state()
        self._refresh()
        return True

    def save_dialog(self) -> bool:
        """Let the user choose a file and save the chills to it; return whether that was done."""
        if not self._can_save():
            return False
        chosen, _filter = QFileDialog.getSaveFileName(
            self,
            self.tr("Save chills"),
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
        """Save the chills to ``path``, replacing it; return whether that was done.

        Nothing is written without a chill or with one that is not complete, and a message says so.
        The user is asked first when another program changed the file of the panel, and may then
        choose another file. The file of the open project and a name that ends in ``.mrcast`` are
        refused with a message, also through a link.
        """
        return self._save(path, ask_if_exists=False)

    def _save(self, path: Path, *, ask_if_exists: bool) -> bool:
        """As :meth:`save_file`; with ``ask_if_exists`` every existing file needs a question."""
        if not self._can_save():
            return False
        chills, state = self._chills, self._state()
        content = chill_file_text(chills).encode("utf-8")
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
            write_chill_file(path, chills)
        except ChillFileError as error:
            _log.warning("cannot save chills: %s", error)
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
            _log.warning("cannot save chills: %s may be the open project (%r)", path, error)
            self._show_not_saved(path, describe_error(error))
            return True
        if leads_to_project_name(path):
            _log.warning("cannot save chills: %s leads to the name of a project", path)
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
        """Whether every chill is complete; if not, say so and go to the first field to correct."""
        if self.forms and not self._wrong:
            return True
        self._note_lost_file()
        title = self.tr("Cannot save chills")
        if not self.forms:
            self._show_error(title, self.tr("There is no chill to save."))
            return False
        first = next(iter(self._wrong.values()))[0]
        self._show_error(
            title,
            " ".join(
                (
                    self._wrong_text(),
                    self.tr("The chills are saved only when every one is complete."),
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
            "those changes with the chills in the panel."
        ).format(name=path.name)

    def _ask_about_loss(self, texts: Sequence[str]) -> Replace:
        """Ask whether to replace the file although something is lost; Cancel is the default."""
        consequence = self.tr("Cancel writes nothing and keeps the chills in the panel.")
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

        Without a chill, or with one that is not complete, nothing can be saved: then the question
        says so and offers only to discard the changes. ``False`` when the user cancels, or wants to
        save but the chills were not saved.
        """
        if not self.is_modified:
            return True
        buttons = QMessageBox.StandardButton
        title = self.tr("Unsaved changes")
        if not self.forms or self._wrong:
            reason = self._wrong_text() if self.forms else self.tr("There is no chill to save.")
            question = " ".join(
                (
                    self.tr("The chills have unsaved changes. They cannot be saved as they are."),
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
            self.tr("The chills have unsaved changes. Save them?"),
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
        """Count the chills as unsaved if, and only if, the file of the panel has not got them."""
        if self._path is not None:
            self._changed_outside = present_bytes(self._path) != self._file_bytes
            self._refresh()

    def _show_not_saved(self, path: Path, reason: str) -> None:
        self._note_lost_file()  # first: the message then stands beside "Unsaved changes"
        problem = self.tr("{name} was not saved.").format(name=path.name)
        self._show_error(self.tr("Cannot save chills"), f"{problem}\n\n{reason}")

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
        self.setWindowTitle(self.tr("Chills"))
        self.stored_label.setText(
            self.tr(
                "Not stored in the project: save the chills to a file of their own. The sizes and "
                "the material are yours to enter; the program proposes none. It does not check "
                "here whether a chill touches the casting or reaches into it."
            )
        )
        self.open_button.setText(self.tr("Open..."))
        self.save_button.setText(self.tr("Save..."))
        self.add_buttons["block"].setText(self.tr("Add a block"))
        self.add_buttons["cylinder"].setText(self.tr("Add a cylinder"))
        self._retranslate_forms()
        # The separator follows the language; the values do not change with it.
        self._loading = True
        try:
            for form in self.forms:
                for entry in itertools.chain.from_iterable(form.numbers.values()):
                    entry.show_decimal_point(self.decimal_point())
        finally:
            self._loading = False
        self._refresh()

    def _chill_text(self, form: ChillForm) -> str:
        """What the heading calls a chill: its number in the 3D view, its shape and its name."""
        number = self.forms.index(form) + 1
        name = form.name.edit.text().strip()
        if form.kind == "block":
            text = self.tr("{number}. Block {name}")
        else:
            text = self.tr("{number}. Cylinder {name}")
        return text.format(number=number, name=name).rstrip()

    def _field_text(self, name: str) -> str:
        """The label of a field, or the caption of the point or the direction."""
        return {
            "name": self.tr("Name"),
            "material_id": self.tr("Material ID"),
            "length_m": self.tr("Length (mm)"),
            "width_m": self.tr("Width (mm)"),
            "thickness_m": self.tr("Thickness (mm)"),
            "diameter_m": self.tr("Diameter (mm)"),
            "turn_rad": self.tr("Turn on the surface (degrees)"),
            "contact_m": self.tr("Middle of the contact face (mm)"),
            "out": self.tr("Direction out of the metal"),
        }[name]

    def _retranslate_forms(self) -> None:
        for number, form in enumerate(self.forms, start=1):
            of = self.tr("Chill {number}").format(number=number)
            form.delete_button.setText(self.tr("Delete"))
            form.delete_button.setAccessibleName(self.tr("Delete: {chill}").format(chill=of))
            form.place_button.setText(self.tr("Place in the 3D view"))
            form.place_button.setAccessibleName(
                self.tr("Place in the 3D view: {chill}").format(chill=of)
            )
            form.place_note.setText(
                self.tr(
                    "Click on the casting to put the contact face there. Drag a chill to move it. "
                    "Esc ends the placing."
                )
            )
            for name, entries in form.fields.items():
                text = self._field_text(name)
                if len(entries) == 1:
                    entries[0].set_label(text, of)
                    continue
                for component, entry in zip(COMPONENTS, entries, strict=True):
                    entry.set_label(component, f"{of}, {text}")
            form.contact_line.caption.setText(self._field_text("contact_m"))
            form.out_line.caption.setText(self._field_text("out"))

    def file_text(self) -> str:
        """Return the file of the chills and whether something is not saved."""
        if self._path is None:
            name = self.tr("File: none yet")
        else:
            name = self.tr("File: {name}").format(name=self._path.name)
        if not self.is_modified:
            return name
        unsaved = self.tr("Unsaved changes")
        return f"{name}\n{unsaved}"

    def status_text(self) -> str:
        """Return how many chills there are, and which of them are not complete."""
        if not self.forms:
            return self.tr("There is no chill yet.")
        count = self.tr("Chills: {count}.").format(count=len(self.forms))
        rest = self._wrong_text() if self._wrong else self.tr("No value is missing or wrong.")
        return f"{count} {rest}"

    def _wrong_text(self) -> str:
        names = ", ".join(self._chill_text(self.forms[index]) for index in self._wrong)
        return self.tr("Chills with a missing or wrong value: {names}.").format(names=names)


def _show_note(label: QLabel, text: str) -> None:
    label.setText(_breakable(text, label))
    label.setVisible(bool(text))
