"""The fields for every key of the input file of a solidification run.

:class:`SolidificationInputForm` shows a
:class:`~mrfoundry.app.solidification_input_file.SolidificationInputFile` and gives one back. It
opens and writes no file: :mod:`mrfoundry.app.solidification_input_panel` does. Lengths are entered
in mm and temperatures in degrees Celsius; the conversions to SI happen here (rule 1).

Every physical value starts empty, and the form knows no default and no example for one. An empty
optional field stays out of the file.

A problem and a note
--------------------

What the reader or the writer of the file would refuse is a *problem*: it stands below its field in
bold, and there is nothing to save until it is corrected. A body from an STL file without a unit
counts as one, because the file cannot be used without it.

What the file can hold but a run would refuse or miss, such as a missing end time, is a *note*. It
stands below its field too, and the inputs can be saved. So a file that the reader accepts can be
opened and saved again as it is. The notes are no full check: the estimate of the run is.

Fields that are not in use, such as those of a convection where none is chosen, are hidden and not
saved.

Bodies from the list of risers, the gating system and the chills
----------------------------------------------------------------

:attr:`SolidificationInputForm.bodies_requested` asks the owner to build the models of the risers of
the list, of the parts of the gating system or of the chills; it answers with
:meth:`SolidificationInputForm.put_bodies`. Their role tells the sources apart
(:data:`TAKEN_ROLES`). Such a body is known as one of its source until the user changes it or the
inputs of a file are shown, because the file does not say where a body comes from.
:meth:`SolidificationInputForm.uncertain_bodies` then finds those that the name of their model file
makes look like one.

Thermocouples in the 3D view
----------------------------

The button of a thermocouple asks for a place on the casting
(:attr:`SolidificationInputForm.placing_requested`); the owner shows the 3D view and answers with
:meth:`SolidificationInputForm.set_place`. The depth below that place moves the point into the
metal. The coordinates show the result, and only they are part of the inputs. When the user types
another coordinate, the point no longer belongs to the place, which is forgotten together with the
depth.
"""

from __future__ import annotations

import itertools
from collections.abc import Callable, Iterator, Sequence
from pathlib import Path
from typing import Final

from PySide6.QtCore import QEvent, Qt, Signal
from PySide6.QtWidgets import (
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from mrfoundry.app.chill_bodies import is_chill_file_name
from mrfoundry.app.gating_bodies import is_gating_file_name
from mrfoundry.app.input_entries import Allowed as _Allowed
from mrfoundry.app.input_entries import ChoiceEntry as _ChoiceEntry
from mrfoundry.app.input_entries import Entry as _Entry
from mrfoundry.app.input_entries import NumberEntry as _NumberEntry
from mrfoundry.app.input_entries import in_layout_order as _in_layout_order
from mrfoundry.app.model_readers import STEP_SUFFIXES, model_format_for
from mrfoundry.app.number_text import C_DECIMAL_POINT, localize_number
from mrfoundry.app.project_panel import MOLD_TOP_LABELS
from mrfoundry.app.riser_bodies import is_riser_file_name
from mrfoundry.app.side_panel import plain_tool_tip
from mrfoundry.app.solidification_input_entries import (
    ADIABATIC,
    CONVECTION,
    SYMMETRY_PLANE,
    CheckEntry,
    ConditionEntries,
    FileEntry,
    ItemList,
    ItemRow,
    KeysEntry,
    NumberListEntry,
    SourcedTemperature,
    TextEntry,
    length_entry,
)
from mrfoundry.app.solidification_input_file import (
    _BODY_ROLES,
    BodyFile,
    SandThickness,
    SolidificationInputFile,
)
from mrfoundry.app.thermocouple_place import SurfacePlace
from mrfoundry.core.units import LENGTH_UNITS, mm_text
from mrfoundry.geometry.model_readers import StlReader, UnsupportedFormatError
from mrfoundry.mesh.material_domain import INTERFACE_AREA_RTOL
from mrfoundry.solid import OuterConditions, Side, Thermocouple
from mrfoundry.workflow import BodyRole
from mrfoundry.workflow.solidification import CASTING_BODY_NAME

__all__ = ["TAKEN_ROLES", "SolidificationInputForm", "empty_content"]

TAKEN_ROLES: Final = (BodyRole.RISER, BodyRole.GATING, BodyRole.CHILL)
"""The roles of the bodies that a button takes from a panel of the main window: the risers from the
list of risers, the gating from the parts of the gating system, the chills from the panel
"Chills"."""
_IS_FILE_NAME: Final = {
    BodyRole.RISER: is_riser_file_name,
    BodyRole.GATING: is_gating_file_name,
    BodyRole.CHILL: is_chill_file_name,
}
"""Whether a file name looks like that of a model which the program wrote for such a body."""

_BOX_SIDES: Final = tuple(side for side in Side if side is not Side.OUTSIDE)
"""The sides of the mold box, in the order of the pairs of ``sand_thickness_m``."""
_OTHER: Final = "other"
_UP_VECTORS: Final = {
    "+x": (1.0, 0.0, 0.0),
    "-x": (-1.0, 0.0, 0.0),
    "+y": (0.0, 1.0, 0.0),
    "-y": (0.0, -1.0, 0.0),
    "+z": (0.0, 0.0, 1.0),
    "-z": (0.0, 0.0, -1.0),
}


def _axis_along(vector: Sequence[float]) -> int | None:
    """The axis that ``vector`` lies along, or ``None``.

    It allows the same small part across the axis as a run with an open top does.
    """
    largest = max(abs(value) for value in vector)
    along = [
        axis for axis, value in enumerate(vector) if abs(value) > INTERFACE_AREA_RTOL * largest
    ]
    return along[0] if len(along) == 1 else None


def empty_content(path: Path) -> SolidificationInputFile:
    """The content of an input file without any key."""
    return SolidificationInputFile(
        path=path,
        end_time_s=None,
        stop_when_solid=True,  # what the reader takes without the key
        output_times_s=(),
        safety_factor=None,
        time_step_s=None,
        alloy_id=None,
        sand_material=None,
        mold_type=None,
        pour_temperature_k=None,
        mold_temperature_k=None,
        sand_thickness_m=None,
        spacing_m=None,
        thinnest_wall_m=None,
        metal_contents=True,  # the same
        open_casting_top=False,
        up=None,
        mold_above_open_top_m=None,
        bodies=(),
        outer=None,
        thermocouples=(),
    )


def _given[ValueT](value: ValueT | None) -> ValueT:
    """``value`` of a field that was checked before."""
    if value is None:
        raise ValueError("a value is missing: the fields were not checked before")
    return value


def _three(entries: Sequence[_NumberEntry]) -> tuple[float, float, float]:
    first, second, third = (_given(entry.value) for entry in entries)
    return first, second, third


def _needs_unit(path: Path) -> bool | None:
    """Whether the model file ``path`` carries no length unit; ``None`` for an unknown format."""
    try:
        return not model_format_for(path).declares_units
    except UnsupportedFormatError:
        return None


def _can_be_a_path(path: Path) -> bool:
    if "\0" in str(path):  # no system has such a file
        return False
    try:
        str(path).encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


class BodyRow(ItemRow):
    """One body besides the casting."""

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.name = TextEntry(self, required=True)
        self.role = _ChoiceEntry(self, _BODY_ROLES)
        self.file = FileEntry(self)
        self.unit = _ChoiceEntry(self, LENGTH_UNITS, required=False)
        self.material = TextEntry(self)
        self.open_top = CheckEntry(self)
        self._set_entries(self.name, self.role, self.file, self.unit, self.material, self.open_top)
        self._source: BodyRole | None = None
        """Which of :data:`TAKEN_ROLES` the body was taken as, or ``None``."""
        self._as_taken: object = None
        """The :meth:`_entered` of the body as it was taken."""
        self._is_read = False
        """Whether the body was read from a file, which does not say where it comes from."""

    def _entered(self) -> object:
        return tuple(entry.state() for entry in self.entries)

    def show_body(self, body: BodyFile, *, is_taken: bool) -> None:
        """Put ``body`` into the fields; ``is_taken`` tells that it comes from a panel."""
        self.name.set_value(body.name)
        self.role.set_choice(body.role.value)
        self.file.set_path(body.path)
        self.unit.set_choice(body.unit)
        self.material.set_value(body.material)
        self.open_top.box.setChecked(body.open_top)
        self._source = body.role if is_taken else None
        self._as_taken = self._entered() if is_taken else None
        self._is_read = not is_taken

    def is_taken(self, role: BodyRole) -> bool:
        """Whether this was certainly taken as ``role``, and the user has not changed it since."""
        return self._source is role and self._as_taken == self._entered()

    def may_be_taken(self, role: BodyRole) -> bool:
        """Whether this can be one taken as ``role``: by what is known, or by its file name."""
        path = self.file.path
        return self._source is role or (
            self._is_read
            and self.role.choice == role.value
            and path is not None
            and _IS_FILE_NAME[role](path.name)
        )


class ThermocoupleRow(ItemRow):
    """One thermocouple."""

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.name = TextEntry(self, required=True)
        self.place_button = QPushButton(self)
        self.place_button.setCheckable(True)
        self.depth_below = length_entry(self, _Allowed.NOT_NEGATIVE)
        """How far the point is below :attr:`place`; not part of the inputs."""
        self.position = tuple(length_entry(self, _Allowed.ANY, required=True) for _ in range(3))
        self._set_entries(self.name, self.depth_below, *self.position)
        self._layout.insertWidget(self._layout.indexOf(self.depth_below), self.place_button)
        self.decimal_point: Callable[[], str] = lambda: C_DECIMAL_POINT
        self.place: SurfacePlace | None = None
        """The place on the casting that the coordinates come from, or ``None``."""
        self._can_place = False
        self._is_locked = False
        # Before the form hears of the change, so that it sees the coordinates that belong to it.
        self.depth_below.changed.connect(self._apply_depth)
        for entry in self.position:
            entry.changed.connect(self._on_position_changed)

    @property
    def point_m(self) -> tuple[float, float, float] | None:
        """The point in model coordinates, or ``None`` while a coordinate is missing."""
        x_m, y_m, z_m = (entry.value for entry in self.position)
        return None if x_m is None or y_m is None or z_m is None else (x_m, y_m, z_m)

    @property
    def is_too_deep(self) -> bool:
        """Whether the depth leaves the metal below the place again."""
        depth_m = self.depth_below.value
        return self.place is not None and depth_m is not None and not self.place.holds(depth_m)

    def set_place(self, place: SurfacePlace) -> None:
        """Take the coordinates from ``place`` and the depth."""
        self.place = place
        self._apply_depth()

    def forget_place(self) -> None:
        """Let the coordinates stand for themselves, without a depth."""
        self.place = None
        self.depth_below.set_value(None, C_DECIMAL_POINT)

    def _placed_point_m(self) -> tuple[float, float, float] | None:
        """The point that the place and the depth give; a depth that is refused counts as 0."""
        if self.place is None:
            return None
        depth_m = self.depth_below.value
        is_used = depth_m is not None and depth_m >= 0.0 and self.place.holds(depth_m)
        return self.place.point_below_m(_given(depth_m) if is_used else 0.0)

    def _apply_depth(self) -> None:
        point_m = self._placed_point_m()
        if point_m is None:
            return
        for entry, value in zip(self.position, point_m, strict=True):
            # The form hears of one change only: that of the depth or of the place.
            blocked = entry.blockSignals(True)
            entry.set_value(value, self.decimal_point())
            entry.blockSignals(blocked)

    def _on_position_changed(self) -> None:
        # Another decimal separator changes the text too, but not the value.
        if self.place is not None and self.point_m != self._placed_point_m():
            self.forget_place()

    def set_placing_state(self, *, available: bool, active: bool, description: str) -> None:
        """Show whether the point can be placed in the 3D view and whether that is going on."""
        self._can_place = available
        self.place_button.setChecked(active)
        self.place_button.setToolTip("" if available else plain_tool_tip(description))
        self.place_button.setAccessibleDescription(description)
        self._enable_place_button()

    def _enable_place_button(self) -> None:
        self.place_button.setEnabled(self._can_place and not self._is_locked)

    def set_locked(self, locked: bool) -> None:
        super().set_locked(locked)
        self._is_locked = locked
        self._enable_place_button()


class SolidificationInputForm(QWidget):
    """Every field of the input file, one below the other.

    Every user-visible string is set in :meth:`retranslate_ui`, except the problems and notes,
    which :meth:`refresh` sets.
    """

    changed = Signal()
    """The user changed an input."""
    rows_changed = Signal()
    """The user added or removed a body or a thermocouple."""
    placing_requested = Signal(object)
    """The user wants to place this :class:`ThermocoupleRow` in the 3D view; ``None`` to stop."""
    thermocouples_changed = Signal()
    """:meth:`thermocouple_points` gives something else than before."""
    bodies_requested = Signal(object)
    """The user wants the bodies of this role, one of :data:`TAKEN_ROLES`, from their panel."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.decimal_point: Callable[[], str] = lambda: C_DECIMAL_POINT
        self.input_path: Path | None = None
        """The input file, next to which the dialog for the first body file starts."""
        self._loading = False
        self._is_locked = False
        self._has_empty_outer = False
        """Whether the loaded file has an ``outer`` table with nothing in it."""
        self._take_obstacles = dict.fromkeys(TAKEN_ROLES, "")
        self._placing_obstacle = ""
        self._placed_row: ThermocoupleRow | None = None
        self._shown_points: tuple[tuple[str, tuple[float, float, float] | None], ...] = ()
        """What :attr:`thermocouples_changed` has told last."""
        self._layout = QVBoxLayout(self)

        self.run_heading = self._section()
        self.end_time = _NumberEntry(self, required=False)
        self.stop_when_solid = CheckEntry(self)
        self.output_times = NumberListEntry(self)
        self.safety_factor = _NumberEntry(self, allowed=_Allowed.ABOVE_0_TO_1, required=False)
        self.time_step = _NumberEntry(self, required=False)
        self._add(
            self.end_time,
            self.stop_when_solid,
            self.output_times,
            self.safety_factor,
            self.time_step,
        )

        self.material_heading = self._section()
        self.alloy = TextEntry(self)
        self.sand_material = TextEntry(self)
        self.mold_type = TextEntry(self)
        self.pour_temperature = SourcedTemperature(self)
        self.mold_temperature = SourcedTemperature(self)
        self._add(
            self.alloy,
            self.sand_material,
            self.mold_type,
            *self.pour_temperature,
            *self.mold_temperature,
        )

        self.mold_heading = self._section()
        self.sand_by_side = CheckEntry(self)
        self.sand_thickness = length_entry(self, _Allowed.NOT_NEGATIVE)
        self.sand_sides = tuple(length_entry(self, _Allowed.NOT_NEGATIVE) for _ in _BOX_SIDES)
        self.spacing = length_entry(self, _Allowed.POSITIVE)
        self.thinnest_wall = length_entry(self, _Allowed.POSITIVE)
        self.metal_contents = CheckEntry(self)
        self._add(
            self.sand_by_side,
            self.sand_thickness,
            *self.sand_sides,
            self.spacing,
            self.thinnest_wall,
            self.metal_contents,
        )

        self.open_top_heading = self._section()
        self.open_casting_top = CheckEntry(self)
        self.up = _ChoiceEntry(self, (*MOLD_TOP_LABELS, _OTHER), required=False)
        self.up_vector = tuple(_NumberEntry(self, allowed=_Allowed.ANY) for _ in range(3))
        self.mold_above = length_entry(self, _Allowed.NOT_NEGATIVE)
        self._add(self.open_casting_top, self.up, *self.up_vector, self.mold_above)

        self.bodies_heading = self._section()
        self.take_risers_button = QPushButton(self)
        self.take_gating_button = QPushButton(self)
        self.take_chills_button = QPushButton(self)
        self._take_buttons = {
            BodyRole.RISER: self.take_risers_button,
            BodyRole.GATING: self.take_gating_button,
            BodyRole.CHILL: self.take_chills_button,
        }
        taking = QHBoxLayout()
        for role, button in self._take_buttons.items():
            taking.addWidget(button)
            button.clicked.connect(
                lambda _checked=False, role=role: self.bodies_requested.emit(role)
            )
        self._layout.addLayout(taking)
        self.risers_note = self._text()
        self.gating_note = self._text()
        self.chills_note = self._text()
        self._take_notes = {
            BodyRole.RISER: self.risers_note,
            BodyRole.GATING: self.gating_note,
            BodyRole.CHILL: self.chills_note,
        }
        for note in self._take_notes.values():
            note.hide()
        self.bodies = ItemList(self, self._new_body_row)
        self._layout.addWidget(self.bodies)

        self.outer_heading = self._section()
        self.outer_note = self._text()
        self.open_metal = ConditionEntries(self, may_cut=False)
        self.sides = {
            side: ConditionEntries(self, may_cut=side is not Side.OUTSIDE) for side in Side
        }
        for condition in self._conditions():
            self._add(*condition)

        self.thermocouples_heading = self._section()
        self.placing_note = self._text()
        self.placing_note.hide()
        self.thermocouples = ItemList(self, self._new_thermocouple_row)
        self._layout.addWidget(self.thermocouples)
        self._layout.addStretch(1)

        for entry in self._fixed_entries():
            entry.changed.connect(self._on_changed)
        for rows in (self.bodies, self.thermocouples):
            rows.changed.connect(self._on_changed)
            rows.count_changed.connect(self._on_rows_changed)
        self.stop_when_solid.box.setChecked(empty_content(Path()).stop_when_solid)
        self.metal_contents.box.setChecked(empty_content(Path()).metal_contents)
        self.retranslate_ui()

    def _add(self, *entries: _Entry) -> None:
        for entry in entries:
            self._layout.addWidget(entry)

    def _text(self) -> QLabel:
        label = QLabel(self)
        label.setTextFormat(Qt.TextFormat.PlainText)
        label.setWordWrap(True)
        self._layout.addWidget(label)
        return label

    def _section(self) -> QLabel:
        """A heading; what is added next stands below it."""
        self._layout.addSpacing(self._layout.spacing())
        label = self._text()
        font = label.font()
        font.setBold(True)
        font.setUnderline(True)
        label.setFont(font)
        return label

    # -- entries -----------------------------------------------------------------------

    def _conditions(self) -> tuple[ConditionEntries, ...]:
        return self.open_metal, *self.sides.values()

    def _fixed_entries(self) -> list[_Entry]:
        """Every entry outside the lists, also a hidden one."""
        items = (self._layout.itemAt(index) for index in range(self._layout.count()))
        widgets = (item.widget() for item in items if item is not None)
        return [widget for widget in widgets if isinstance(widget, _Entry)]

    def _row_entries(self) -> list[_Entry]:
        rows: tuple[ItemRow, ...] = (*self.bodies.rows, *self.thermocouples.rows)
        return [entry for row in rows for entry in row.entries]

    def entries(self) -> list[_Entry]:
        """Every entry in use, from top to bottom."""
        unused = self._unused_entries()
        return [
            widget
            for widget in _in_layout_order(self._layout)
            if isinstance(widget, _Entry) and widget not in unused
        ]

    def _unused_entries(self) -> set[_Entry]:
        by_side = self.sand_by_side.box.isChecked()
        unused: set[_Entry] = {self.sand_thickness} if by_side else set(self.sand_sides)
        if self.up.choice != _OTHER:
            unused.update(self.up_vector)
        for condition in self._conditions():
            if condition.kind.choice != CONVECTION:
                unused.update(condition.of_convection)
        return unused

    def state(self) -> object:
        """Everything entered that a file would hold, to tell whether it was saved."""
        # The coordinates hold what the depth has done.
        depths: set[_Entry] = {row.depth_below for row in self.thermocouples.rows}
        unused = self._unused_entries() | depths

        def state(entry: _Entry) -> object:
            return None if entry in unused else entry.state()

        rows: tuple[tuple[ItemRow, ...], ...] = (
            tuple(self.bodies.rows),
            tuple(self.thermocouples.rows),
        )
        return (
            tuple(map(state, self._fixed_entries())),
            tuple(tuple(tuple(map(state, row.entries)) for row in part) for part in rows),
        )

    def _on_changed(self) -> None:
        if not self._loading:
            self.refresh()
            self.changed.emit()

    def _on_rows_changed(self) -> None:
        if self._placed_row is not None and self._placed_row not in self.thermocouples.rows:
            self.placing_requested.emit(None)
        self._retranslate_rows()
        self._on_changed()
        self.rows_changed.emit()

    def set_locked(self, locked: bool) -> None:
        """Forbid the user every change of the inputs, which stay readable, or allow it again."""
        self._is_locked = locked
        for entry in self._fixed_entries():
            entry.set_locked(locked)
        for rows in (self.bodies, self.thermocouples):
            rows.set_locked(locked)
        self._enable_taking()

    # -- content -----------------------------------------------------------------------

    def content(self, path: Path) -> SolidificationInputFile:
        """The inputs as the content of the file ``path``; there must be no :meth:`problems`."""
        return SolidificationInputFile(
            path=path,
            end_time_s=self.end_time.value,
            stop_when_solid=self.stop_when_solid.box.isChecked(),
            output_times_s=_given(self.output_times.values),
            safety_factor=self.safety_factor.value,
            time_step_s=self.time_step.value,
            alloy_id=self.alloy.value,
            sand_material=self.sand_material.value,
            mold_type=self.mold_type.value,
            pour_temperature_k=self.pour_temperature.read(),
            mold_temperature_k=self.mold_temperature.read(),
            sand_thickness_m=self._sand_thickness_m(),
            spacing_m=self.spacing.value,
            thinnest_wall_m=self.thinnest_wall.value,
            metal_contents=self.metal_contents.box.isChecked(),
            open_casting_top=self.open_casting_top.box.isChecked(),
            up=self._up(),
            mold_above_open_top_m=self.mold_above.value,
            bodies=tuple(
                BodyFile(
                    name=_given(row.name.value),
                    role=BodyRole(_given(row.role.choice)),
                    path=_given(row.file.path),
                    unit=row.unit.choice,
                    material=row.material.value,
                    open_top=row.open_top.box.isChecked(),
                )
                for row in self.bodies.rows
            ),
            outer=self._outer(),
            thermocouples=tuple(
                Thermocouple(_given(row.name.value), _three(row.position))
                for row in self.thermocouples.rows
            ),
        )

    def _sand_thickness_m(self) -> SandThickness | None:
        if not self.sand_by_side.box.isChecked():
            return self.sand_thickness.value
        if all(entry.is_blank for entry in self.sand_sides):
            return None
        return tuple(
            (_given(low.value), _given(high.value))
            for low, high in itertools.batched(self.sand_sides, 2, strict=True)
        )

    def _up(self) -> tuple[float, float, float] | None:
        choice = self.up.choice
        if choice is None:
            return None
        return _three(self.up_vector) if choice == _OTHER else _UP_VECTORS[choice]

    def _outer(self) -> OuterConditions | None:
        sides = {
            side: condition
            for side, fields in self.sides.items()
            if (condition := fields.read()) is not None
        }
        open_metal = self.open_metal.read()
        if not sides and open_metal is None and not self._has_empty_outer:
            return None
        return OuterConditions(sides, open_metal)

    def show_content(self, content: SolidificationInputFile) -> None:
        """Put ``content`` into the fields and empty every field it has no value for."""
        if self._placed_row is not None:  # it may become a thermocouple of another file
            self.placing_requested.emit(None)
        point = self.decimal_point()
        self._loading = True
        try:
            self.end_time.set_value(content.end_time_s, point)
            self.stop_when_solid.box.setChecked(content.stop_when_solid)
            self.output_times.set_values(content.output_times_s, point)
            self.safety_factor.set_value(content.safety_factor, point)
            self.time_step.set_value(content.time_step_s, point)
            self.alloy.set_value(content.alloy_id)
            self.sand_material.set_value(content.sand_material)
            self.mold_type.set_value(content.mold_type)
            self.pour_temperature.show(content.pour_temperature_k, point)
            self.mold_temperature.show(content.mold_temperature_k, point)
            thickness = content.sand_thickness_m
            pairs = thickness if isinstance(thickness, tuple) else None
            self.sand_by_side.box.setChecked(pairs is not None)
            self.sand_thickness.set_value(
                None if isinstance(thickness, tuple) else thickness, point
            )
            by_side = itertools.chain.from_iterable(pairs or ((None, None),) * 3)
            for entry, value in zip(self.sand_sides, by_side, strict=True):
                entry.set_value(value, point)
            self.spacing.set_value(content.spacing_m, point)
            self.thinnest_wall.set_value(content.thinnest_wall_m, point)
            self.metal_contents.box.setChecked(content.metal_contents)
            self.open_casting_top.box.setChecked(content.open_casting_top)
            self._show_up(content.up, point)
            self.mold_above.set_value(content.mold_above_open_top_m, point)
            self.bodies.set_count(len(content.bodies))
            for row, body in zip(self.bodies.rows, content.bodies, strict=True):
                row.show_body(body, is_taken=False)
            outer = content.outer
            given = OuterConditions() if outer is None else outer
            self._has_empty_outer = outer is not None and not (outer.sides or outer.open_metal)
            self.open_metal.show(given.open_metal, point)
            for side, fields in self.sides.items():
                fields.show(given.sides.get(side), point)
            self.thermocouples.set_count(len(content.thermocouples))
            for place, thermocouple in zip(
                self.thermocouples.rows, content.thermocouples, strict=True
            ):
                place.forget_place()  # the row may have been one of the file before
                place.name.set_value(thermocouple.name)
                for entry, value in zip(place.position, thermocouple.position_m, strict=True):
                    entry.set_value(value, point)
        finally:
            self._loading = False
        self._retranslate_rows()
        self.refresh()

    def _show_up(self, up: tuple[float, float, float] | None, point: str) -> None:
        # By the text, which tells -0.0 from 0.0: the vector is saved as it was read.
        choice = next((key for key, vector in _UP_VECTORS.items() if repr(vector) == repr(up)), "")
        self.up.set_choice(None if up is None else choice or _OTHER)
        vector = up if up is not None and not choice else (None, None, None)
        for entry, value in zip(self.up_vector, vector, strict=True):
            entry.set_value(value, point)

    # -- checks ------------------------------------------------------------------------

    def refresh(self) -> None:
        """Show the fields in use, and below each one what is wrong or worth to know."""
        unused = self._unused_entries()
        for entry in self._fixed_entries():
            entry.setVisible(entry not in unused)
        side_kinds = [condition.kind for condition in self.sides.values()]
        problems = self.problems()
        notes: dict[_Entry, str] = {}
        for entry, text in self._notes():
            notes.setdefault(entry, text)
        for entry, text in (*self._replaced_thickness_notes(), *self._oblique_direction_notes()):
            # Only how the number was read can stand there too, and both are worth to know.
            notes[entry] = f"{text} {notes[entry]}" if entry in notes else text
        for entry in (*self._fixed_entries(), *self._row_entries()):
            shown = entry not in unused and entry not in problems
            beside = (self.outer_note.text(),) if entry in side_kinds else ()
            entry.set_messages(
                problems.get(entry, ""), notes.get(entry, "") if shown else "", beside
            )
        self._show_placing()
        points = self.thermocouple_points()
        if points != self._shown_points and not self._loading:
            self._shown_points = points
            self.thermocouples_changed.emit()

    def problems(self) -> dict[_Entry, str]:
        """The entries that keep the inputs from being saved, from top to bottom, and why."""
        found: dict[_Entry, str] = {}
        for entry, text in (*self._own_problems(), *self._relation_problems()):
            found.setdefault(entry, text)
        return {entry: found[entry] for entry in self.entries() if entry in found}

    def _own_problems(self) -> Iterator[tuple[_Entry, str]]:
        """What is wrong with an entry by itself."""
        for entry in self.entries():
            text = self._own_problem(entry)
            if text:
                yield entry, text

    def _own_problem(self, entry: _Entry) -> str:
        if isinstance(entry, KeysEntry):
            wrong = entry.wrong_key
            if wrong is None:
                return ""
            return self.tr("{key} is not a valid source key.").format(key=wrong)
        if isinstance(entry, _ChoiceEntry):
            return self.tr("Missing: choose one.") if entry.required and entry.is_blank else ""
        if isinstance(entry, TextEntry):
            return self.tr("Missing.") if entry.required and entry.is_blank else ""
        if isinstance(entry, FileEntry):
            if entry.path is None:
                return self.tr("Missing: choose a file.")
            if not _can_be_a_path(entry.path):
                return self.tr("The path has a character that cannot be used here.")
            return ""
        if isinstance(entry, NumberListEntry):
            if entry.values is None:
                return self.tr(
                    "Not a list of numbers. Separate the numbers with semicolons, and type digits "
                    "with a comma or a dot as the decimal separator."
                )
            return ""
        if not isinstance(entry, _NumberEntry):
            return ""
        if entry.is_blank:
            return self.tr("Missing.") if entry.required else ""
        if entry.value is None:
            return self.tr(
                "Not a number. Type digits with a comma or a dot as the decimal separator, and "
                "no blanks."
            )
        return self._limit_text(entry) if self._reader_limits(entry) else ""

    def _reader_limits(self, entry: _NumberEntry) -> bool:
        """Whether the reader refuses a number that ``entry`` does not allow.

        It checks the settings of the run only together with an end time. The other limits are
        those of the run.
        """
        if entry in (self.safety_factor, self.time_step):
            return self.end_time.value is not None
        if any(entry is row.depth_below for row in self.thermocouples.rows):
            return True  # not a value of the file, but one that gives no point
        convections = (entry in condition.of_convection for condition in self._conditions())
        return entry is self.end_time or any(convections)

    def _is_temperature(self, entry: _NumberEntry) -> bool:
        return entry in (
            self.pour_temperature.number,
            self.mold_temperature.number,
            *(condition.environment for condition in self._conditions()),
        )

    def _limit_text(self, entry: _NumberEntry) -> str:
        """Which limit the number of ``entry`` breaks, or an empty text."""
        value = entry.value
        if value is None or entry.allowed.holds(value):
            return ""
        if self._is_temperature(entry):
            return self.tr("Must be above absolute zero.")
        if entry.allowed is _Allowed.NOT_NEGATIVE:
            return self.tr("Must not be negative.")
        if entry.allowed is _Allowed.ABOVE_0_TO_1:
            return self.tr("Must be greater than 0 and at most 1.")
        return self.tr("Must be greater than 0.")

    def _output_times_problem(self) -> str:
        times, end = self.output_times.values, self.end_time.value
        if not times:
            return ""
        if any(later <= earlier for earlier, later in itertools.pairwise(times)):
            return self.tr("Every time must be greater than the one before it.")
        if times[0] < 0.0 or (end is not None and 0.0 < end < times[-1]):
            return self.tr("Every time must lie between 0 and the end of the run.")
        return ""

    def _relation_problems(self) -> Iterator[tuple[_Entry, str]]:
        """What is wrong with an entry because of what another one holds."""
        if self.end_time.value is not None:
            if text := self._output_times_problem():
                yield self.output_times, text
            if not (self.safety_factor.is_blank or self.time_step.is_blank):
                yield self.time_step, self._both_steps_text()
        for temperature in (self.pour_temperature, self.mold_temperature):
            if temperature.number.is_blank and not temperature.source.is_blank:
                yield (
                    temperature.number,
                    self.tr("Missing: a source is given, but no value."),
                )
        if any(not entry.is_blank for entry in self.sand_sides):
            for entry in self.sand_sides:
                if entry.is_blank:
                    yield entry, self.tr("Missing: give a value for every side or for none.")
        for condition in self._conditions():
            if len(condition.source.keys) > 1:
                yield condition.source, self.tr("Only one source key can be given here.")
        for row in self.bodies.rows:
            path = row.file.path
            if path is not None and row.unit.is_blank and _needs_unit(path):
                yield (
                    row.unit,
                    self.tr("Missing: an STL file carries no length unit, so choose one."),
                )
        for place in self.thermocouples.rows:
            if place.is_too_deep:
                yield place.depth_below, self._too_deep_text(place)

    def _too_deep_text(self, row: ThermocoupleRow) -> str:
        thickness_m = 0.0 if row.place is None else row.place.thickness_m
        text = self.tr(
            "{row}: this depth leaves the metal again. Straight below the clicked place the metal "
            "is {thickness} mm thick. Enter a smaller depth; until then the point is on the "
            "surface."
        )
        thickness = localize_number(mm_text(thickness_m), self.decimal_point())
        return text.format(row=row.heading.text(), thickness=thickness)

    def _both_steps_text(self) -> str:
        return self.tr("Give either the share of the largest time step or the time step, not both.")

    def _notes(self) -> Iterator[tuple[_Entry, str]]:
        """What a run would refuse or miss, and how a number was read."""
        needed = self.tr("Missing. The file can be saved without it, but a run needs it.")
        refused = self.tr("A run refuses this value. {limit}")
        for entry in self.entries():
            if isinstance(entry, _NumberEntry) and (limit := self._limit_text(entry)):
                yield entry, refused.format(limit=limit)
        if self.end_time.is_blank:
            yield self.end_time, needed
            if text := self._output_times_problem():
                yield self.output_times, refused.format(limit=text)
            if not (self.safety_factor.is_blank or self.time_step.is_blank):
                yield self.time_step, refused.format(limit=self._both_steps_text())
        if self.sand_material.is_blank:
            yield self.sand_material, needed
        if self.sand_thickness.is_blank:
            yield self.sand_thickness, needed
        if self.sand_sides[0].is_blank:  # no other side is given then, or this is a problem
            yield self.sand_sides[0], needed
        yield from self._no_sand_notes(refused)
        # Without an open top a run does not use the direction, so it accepts any.
        if self._has_open_top() and self._direction() == (0.0, 0.0, 0.0):
            yield self.up_vector[0], self.tr("A run refuses a direction of length 0.")
        yield from self._open_top_notes()
        yield from self._closed_top_notes()
        yield from self._body_notes()
        for row in self.bodies.rows:
            if row.name.value == CASTING_BODY_NAME:
                yield row.name, self.tr("A run refuses this name, which is that of the casting.")
        yield from self._same_name_notes([row.name for row in self.bodies.rows])
        by_side = self.sand_by_side.box.isChecked()
        hidden = (self.sand_thickness,) if by_side else self.sand_sides
        if any(not entry.is_blank for entry in hidden):
            yield (
                self.sand_by_side,
                self.tr("The thickness entered the other way is hidden and will not be saved."),
            )
        yield from self._same_name_notes([row.name for row in self.thermocouples.rows])
        for place in self.thermocouples.rows:
            if place.place is None and not place.depth_below.is_blank:
                yield (
                    place.depth_below,
                    self.tr("Counts from the place that you click next in the 3D view."),
                )
        yield from self._reading_notes()

    def _has_open_top(self) -> bool:
        tops = [self.open_casting_top, *(row.open_top for row in self.bodies.rows)]
        return any(top.box.isChecked() for top in tops)

    def _direction(self) -> tuple[float, float, float] | None:
        """The direction that is up; ``None`` when the project gives it or a number is missing."""
        choice = self.up.choice
        if choice is None:
            return None
        if choice != _OTHER:
            return _UP_VECTORS[choice]
        x, y, z = (entry.value for entry in self.up_vector)
        return None if x is None or y is None or z is None else (x, y, z)

    def _upper_side(self) -> Side | None:
        """The side that is up; ``None`` when the project gives it or it is along no axis."""
        vector = self._direction()
        axis = None if vector is None else _axis_along(vector)
        if vector is None or axis is None:
            return None
        return _BOX_SIDES[2 * axis + (vector[axis] > 0.0)]

    def _oblique_direction_notes(self) -> Iterator[tuple[_Entry, str]]:
        """That a run with an open top refuses a direction along no axis."""
        vector = self._direction()
        if vector is None or not any(vector) or not self._has_open_top():
            return
        if _axis_along(vector) is None:
            yield (
                self.up_vector[0],
                self.tr(
                    "With an open top, a run refuses a direction that lies along no axis. Turn the "
                    "model first, or choose an axis."
                ),
            )

    def _no_sand_notes(self, refused: str) -> Iterator[tuple[_Entry, str]]:
        """Where a run refuses a sand thickness of 0."""
        by_side = self.sand_by_side.box.isChecked()
        used = self.sand_sides if by_side else (self.sand_thickness,)
        if all(entry.value == 0.0 for entry in used):
            yield used[0], refused.format(limit=self.tr("At least one side needs sand."))
        if not by_side:
            return
        has_open_top = self._has_open_top()
        upper = self._upper_side() if has_open_top else None
        for side, entry in zip(_BOX_SIDES, self.sand_sides, strict=True):
            if entry.value != 0.0:
                continue
            if side is upper:
                limit = self.tr(
                    "The open top points to this side, so it needs sand. For a mold that ends "
                    "level with the open top, enter a thickness above 0 here and 0 as the height "
                    "of the mold above the open top."
                )
                yield entry, refused.format(limit=limit)
                continue
            texts = []
            if self.sides[side].kind.choice != SYMMETRY_PLANE:
                limit = self.tr(
                    "0 is only for a side where the casting is cut at a plane of symmetry. Choose "
                    "that condition for the side, or enter a thickness above 0."
                )
                texts.append(refused.format(limit=limit))
            if has_open_top and upper is None:
                texts.append(
                    self.tr(
                        "If the open top points to this side, a run refuses 0 in any case: enter a "
                        "thickness above 0, and for a mold that ends level with the open top 0 as "
                        "the height of the mold above it."
                    )
                )
            if texts:
                yield entry, " ".join(texts)

    def _replaced_thickness_notes(self) -> Iterator[tuple[_Entry, str]]:
        """That the mold height above an open top takes the place of a sand thickness."""
        height = self.mold_above.value
        if height is None or height < 0.0 or not self._has_open_top():
            return
        side = self._upper_side()
        if side is None:
            yield (
                self.mold_above,
                self.tr(
                    "This height replaces the sand thickness on the upper side. The thickness "
                    "entered there must still be above 0."
                ),
            )
        else:
            yield (
                self.mold_above,
                self.tr(
                    "This height replaces the sand thickness on the side {side}. The thickness "
                    "entered there must still be above 0."
                ).format(side=side.value),
            )
        if not self.sand_by_side.box.isChecked():
            if (self.sand_thickness.value or 0.0) > 0.0:
                yield (
                    self.sand_thickness,
                    self.tr(
                        "Not used on the upper side: the mold height above the open top replaces "
                        "it there."
                    ),
                )
        elif side is not None:
            entry = self.sand_sides[_BOX_SIDES.index(side)]
            if (entry.value or 0.0) > 0.0:
                yield (
                    entry,
                    self.tr("Not used: the mold height above the open top replaces it."),
                )

    def _open_top_notes(self) -> Iterator[tuple[_Entry, str]]:
        if self._has_open_top():
            if self.open_metal.kind.is_blank:
                yield (
                    self.open_metal.kind,
                    self.tr("Missing. A run with an open top needs this condition."),
                )
            return
        for entry in (self.mold_above, self.open_metal.kind, self.sides[Side.OUTSIDE].kind):
            if not entry.is_blank:
                yield entry, self.tr("A run refuses this value, because nothing has an open top.")

    def _closed_top_notes(self) -> Iterator[tuple[_Entry, str]]:
        """Where a run refuses a plane of symmetry, because it would close an open top."""
        height = self.mold_above.value
        if height is None or height < 0.0 or not self._has_open_top():
            return
        upper = self._upper_side()
        for side in _BOX_SIDES if upper is None else (upper,):
            kind = self.sides[side].kind
            if kind.choice != SYMMETRY_PLANE:
                continue
            if upper is None:
                yield (
                    kind,
                    self.tr(
                        "If the open top points to this side, a run refuses a plane of symmetry "
                        "here, because with the mold height given above it the plane would close "
                        "the open top. Choose the condition of the upper surface of the mold then, "
                        "for example heat transfer to the environment."
                    ),
                )
            else:
                yield (
                    kind,
                    self.tr(
                        "A run refuses a plane of symmetry here, because the open top points to "
                        "this side and with the mold height given above it the plane would close "
                        "it. Choose the condition of the upper surface of the mold, for example "
                        "heat transfer to the environment."
                    ),
                )

    def _body_notes(self) -> Iterator[tuple[_Entry, str]]:
        for row in self.bodies.rows:
            path = row.file.path
            if path is not None and _needs_unit(path) is None:
                yield row.file, self.tr("A run reads only STL and STEP files.")
            role = row.role.choice
            if role is None or BodyRole(role).category.is_metal:
                continue
            if row.material.is_blank:
                yield (
                    row.material,
                    self.tr("Missing. A run needs the material of a chill, a sleeve or a core."),
                )
            if row.open_top.box.isChecked():
                yield row.open_top, self.tr("Only a riser or a gating system has an open top.")

    def _same_name_notes(self, names: Sequence[TextEntry]) -> Iterator[tuple[_Entry, str]]:
        seen: set[str] = set()
        for entry in names:
            if entry.value in seen:
                yield entry, self.tr("Another entry has this name. A run needs different names.")
            elif entry.value is not None:
                seen.add(entry.value)

    def _reading_notes(self) -> Iterator[tuple[_Entry, str]]:
        """What a typed number was read as, if its separator could be meant otherwise."""
        point = self.decimal_point()
        for entry in self.entries():
            if isinstance(entry, NumberListEntry) and entry.reading:
                numbers = "; ".join(localize_number(value, point) for value in entry.reading)
                yield (
                    entry,
                    self.tr("Read as {numbers}. Only a semicolon separates two numbers.").format(
                        numbers=numbers
                    ),
                )
            reading = entry.other_reading if isinstance(entry, _NumberEntry) else None
            if reading is not None:
                value, grouped = reading
                yield (
                    entry,
                    self.tr(
                        "Read as {value}. Type {grouped} without a separator if that is meant."
                    ).format(value=localize_number(value, point), grouped=grouped),
                )

    # -- thermocouples in the 3D view --------------------------------------------------

    def _new_thermocouple_row(self, parent: QWidget) -> ThermocoupleRow:
        row = ThermocoupleRow(parent)
        row.decimal_point = lambda: self.decimal_point()
        row.place_button.clicked.connect(
            lambda on: self.placing_requested.emit(row if on else None)
        )
        return row

    def thermocouple_points(self) -> tuple[tuple[str, tuple[float, float, float] | None], ...]:
        """The name of every thermocouple, or its number without one, and its point if complete."""
        return tuple(
            (row.name.value or str(number), row.point_m)
            for number, row in enumerate(self.thermocouples.rows, start=1)
        )

    def forget_places(self) -> None:
        """Let every point stand for itself: the clicked places are on another casting."""
        for row in self.thermocouples.rows:
            row.forget_place()

    def set_place(self, row: ThermocoupleRow, place: SurfacePlace) -> None:
        """Put the point of ``row`` below ``place``, which was clicked in the 3D view."""
        if row in self.thermocouples.rows and not self._is_locked:
            row.set_place(place)
            self._on_changed()

    def set_placing_state(self, obstacle: str, row: ThermocoupleRow | None) -> None:
        """Say why no thermocouple can be placed in the 3D view, or which ``row`` is being placed.

        Args:
            obstacle: the reason for the user; empty when the buttons can be pressed.
            row: the thermocouple that the next click in the 3D view places, or ``None``.
        """
        self._placing_obstacle = obstacle
        self._placed_row = row
        self._show_placing()

    def _show_placing(self) -> None:
        placed = self._placed_row
        how = self.tr(
            "Click the place on the casting in the main window. A click beside the casting changes "
            "nothing, and another click on it moves the point. Esc in the 3D view ends the placing."
        )
        note = self._placing_obstacle or (how if placed is not None else "")
        if note != self.placing_note.text():
            self.placing_note.setText(note)
        self.placing_note.setVisible(bool(note) and bool(self.thermocouples.rows))
        for row in self.thermocouples.rows:
            row.set_placing_state(
                available=not self._placing_obstacle,
                active=row is placed,
                description=self._placing_obstacle or (how if row is placed else ""),
            )

    # -- bodies from a panel -----------------------------------------------------------

    def taken_bodies(self, role: BodyRole) -> tuple[BodyRow, ...]:
        """The bodies that were certainly taken as ``role`` from their panel."""
        return tuple(row for row in self.bodies.rows if row.is_taken(role))

    def uncertain_bodies(self, role: BodyRole) -> tuple[BodyRow, ...]:
        """The bodies that can be taken ones, but were changed or read from a file."""
        return tuple(
            row for row in self.bodies.rows if row.may_be_taken(role) and not row.is_taken(role)
        )

    def put_bodies(self, taken: Sequence[BodyFile], replaced: Sequence[BodyRow]) -> None:
        """Put bodies from a panel in the place of the rows ``replaced``, the rest at the end."""
        self._loading = True
        try:
            used = [row for row in self.bodies.rows if row in replaced][: len(taken)]
            self.bodies.remove_rows([row for row in replaced if row not in used])
            before = len(self.bodies.rows)
            self.bodies.set_count(before + len(taken) - len(used))
            for row, body in zip((*used, *self.bodies.rows[before:]), taken, strict=True):
                row.show_body(body, is_taken=True)
        finally:
            self._loading = False
        self._on_rows_changed()

    def set_taking_state(self, role: BodyRole, obstacle: str, note: str) -> None:
        """Say why the bodies ``role`` cannot be taken now, and what is known of those taken.

        Args:
            role: one of :data:`TAKEN_ROLES`.
            obstacle: the reason for the user; empty when the button can be pressed.
            note: the text below the buttons; empty for none.
        """
        self._take_obstacles[role] = obstacle
        self._take_buttons[role].setToolTip(plain_tool_tip(obstacle))
        label = self._take_notes[role]
        if note != label.text():
            label.setText(note)
        label.setVisible(bool(note))
        self._enable_taking()

    def _enable_taking(self) -> None:
        for role, button in self._take_buttons.items():
            button.setEnabled(not (self._take_obstacles[role] or self._is_locked))

    # -- body files --------------------------------------------------------------------

    def _new_body_row(self, parent: QWidget) -> BodyRow:
        row = BodyRow(parent)
        row.file.button.clicked.connect(lambda: self._choose_body_file(row))
        return row

    def _choose_body_file(self, row: BodyRow) -> None:
        near = row.file.path or self.input_path
        patterns = " ".join(f"*{suffix}" for suffix in sorted(StlReader.suffixes | STEP_SUFFIXES))
        models = self.tr("Models ({patterns})").format(patterns=patterns)
        chosen, _filter = QFileDialog.getOpenFileName(
            self,
            self.tr("Choose the model of the body"),
            "" if near is None else str(near.parent),
            ";;".join((models, self.tr("All files (*)"))),
        )
        # The form may have been locked while the dialog was open.
        if chosen and row in self.bodies.rows and not self._is_locked:
            row.file.set_path(Path(chosen))

    # -- texts -------------------------------------------------------------------------

    def changeEvent(self, event: QEvent) -> None:
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()
        super().changeEvent(event)

    def retranslate_ui(self) -> None:
        """Set every user-visible string in the current language."""
        self._retranslate_run()
        self._retranslate_mold()
        self._retranslate_conditions()
        self.bodies_heading.setText(self.tr("Bodies besides the casting"))
        self.take_risers_button.setText(self.tr("Take the risers of the list"))
        self.take_gating_button.setText(self.tr("Take the gating system"))
        self.take_chills_button.setText(self.tr("Take the chills"))
        self.bodies.add_button.setText(self.tr("Add a body"))
        self.thermocouples_heading.setText(self.tr("Thermocouples"))
        self.thermocouples.add_button.setText(self.tr("Add a thermocouple"))
        self._retranslate_rows()
        # The separator follows the language; the inputs do not change with it.
        point = self.decimal_point()
        self._loading = True
        try:
            for entry in (*self._fixed_entries(), *self._row_entries()):
                if isinstance(entry, _NumberEntry | NumberListEntry):
                    entry.show_decimal_point(point)
        finally:
            self._loading = False
        self.refresh()

    def _retranslate_run(self) -> None:
        self.run_heading.setText(self.tr("Run"))
        self.end_time.set_label(self.tr("End of the run at the latest, simulated time (s)"))
        self.stop_when_solid.set_label(self.tr("Stop when all metal is solid"))
        self.output_times.set_label(
            self.tr("Times to store the fields at (s, optional), separated by semicolons")
        )
        self.safety_factor.set_label(
            self.tr(
                "Share of the largest possible time step (a fraction, optional: set by the program)"
            )
        )
        self.time_step.set_label(self.tr("Time step instead of the share (s, optional)"))

        self.material_heading.setText(self.tr("Materials and temperatures"))
        self.alloy.set_label(self.tr("Alloy ID (optional: the alloy of the project)"))
        self.sand_material.set_label(self.tr("Sand material ID in the foundry profile"))
        self.mold_type.set_label(
            self.tr("Mold type (optional, for profile values that depend on it)")
        )
        for entries, text in (
            (
                self.pour_temperature,
                self.tr("Pouring temperature (°C, optional: from the foundry profile)"),
            ),
            (
                self.mold_temperature,
                self.tr("Mold temperature at the start (°C, optional: from the foundry profile)"),
            ),
        ):
            entries.number.set_label(text)
            entries.source.set_label(self.tr("Source keys, separated by commas"), of=text)

    def _retranslate_mold(self) -> None:
        self.mold_heading.setText(self.tr("Sand and voxels"))
        self.sand_by_side.set_label(self.tr("A thickness of its own for every side"))
        self.sand_thickness.set_label(self.tr("Sand thickness around all metal (mm)"))
        for side, entry in zip(_BOX_SIDES, self.sand_sides, strict=True):
            entry.set_label(
                self.tr("Sand thickness on the side {side} (mm)").format(side=side.value)
            )
        self.spacing.set_label(self.tr("Voxel size (mm, optional: chosen automatically)"))
        self.thinnest_wall.set_label(
            self.tr("Thickness of the thinnest wall (mm, optional: estimated)")
        )
        self.metal_contents.set_label(self.tr("Count the true metal in the voxels at its surface"))

        self.open_top_heading.setText(self.tr("Open tops"))
        self.open_casting_top.set_label(self.tr("The top of the casting is open"))
        self.up.set_label(self.tr("Direction that is up (optional: the mold top of the project)"))
        directions = {
            **{str(key): name for key, name in MOLD_TOP_LABELS.items()},
            _OTHER: self.tr("another direction"),
        }
        self.up.set_texts(self._not_given(), directions.__getitem__)
        for axis, entry in zip("XYZ", self.up_vector, strict=True):
            entry.set_label(
                self.tr("{axis} of the direction (no unit)").format(axis=axis),
                of=self.up.label.text(),
            )
        self.mold_above.set_label(self.tr("Mold above the highest open top (mm, optional)"))

    def _not_given(self) -> str:
        return self.tr("(not given)")

    def _retranslate_conditions(self) -> None:
        self.outer_heading.setText(self.tr("Heat at the outer surfaces"))
        self.outer_note.setText(self.tr("A side without a condition lets no heat pass."))
        kinds = {
            CONVECTION: self.tr("heat transfer to the environment"),
            ADIABATIC: self.tr("no heat passes"),
            SYMMETRY_PLANE: self.tr("plane of symmetry"),
        }
        names = [self.tr("Open metal surface")]
        names += [self.tr("Side {name}").format(name=side.value) for side in _BOX_SIDES]
        names.append(
            self.tr("Mold beside the shaft above an open top ({name})").format(
                name=Side.OUTSIDE.value
            )
        )
        for condition, name in zip(self._conditions(), names, strict=True):
            condition.kind.set_label(name, of=self.outer_heading.text())
            condition.kind.set_texts(self._not_given(), kinds.__getitem__)
            condition.coefficient.set_label(self.tr("Heat transfer coefficient (W/(m²·K))"), name)
            condition.source.set_label(self.tr("Source key of the coefficient"), name)
            condition.environment.set_label(self.tr("Temperature of the environment (°C)"), name)

    def _retranslate_rows(self) -> None:
        """Number the rows of the lists and set their texts."""
        remove = self.tr("Remove")
        headings: tuple[tuple[Sequence[ItemRow], str], ...] = (
            (self.bodies.rows, self.tr("Body {number}")),
            (self.thermocouples.rows, self.tr("Thermocouple {number}")),
        )
        for rows, heading in headings:
            for number, row in enumerate(rows, start=1):
                text = heading.format(number=number)
                row.heading.setText(text)
                row.remove_button.setText(remove)
                row.remove_button.setAccessibleName(f"{remove}: {text}")
        roles = {
            BodyRole.RISER.value: self.tr("riser"),
            BodyRole.GATING.value: self.tr("gating system"),
            BodyRole.CHILL.value: self.tr("chill"),
            BodyRole.SLEEVE.value: self.tr("sleeve"),
            BodyRole.CORE.value: self.tr("core"),
        }
        for body in self.bodies.rows:
            of = body.heading.text()
            body.name.set_label(self.tr("Name"), of)
            body.role.set_label(self.tr("Kind of body"), of)
            body.role.set_texts(self.tr("(not chosen)"), roles.__getitem__)
            body.file.set_label(self.tr("Model file, in the coordinates of the casting"), of)
            body.file.set_button(self.tr("Choose a file..."))
            body.unit.set_label(self.tr("Length unit of the file (needed for STL)"), of)
            body.unit.set_texts(self._not_given(), str)
            body.material.set_label(
                self.tr("Material ID (for a chill, a sleeve or a core; not for metal)"), of
            )
            body.open_top.set_label(self.tr("The top is open"), of)
        for place in self.thermocouples.rows:
            of = place.heading.text()
            place.name.set_label(self.tr("Name"), of)
            button = self.tr("Place in the 3D view")
            place.place_button.setText(button)
            place.place_button.setAccessibleName(f"{of}: {button}")
            place.depth_below.set_label(self.tr("Depth below the surface (mm, optional)"), of)
            for axis, entry in zip("XYZ", place.position, strict=True):
                entry.set_label(self.tr("{axis} (mm)").format(axis=axis), of)
