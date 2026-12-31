"""The fields of one part of a gating system in the panel "Gating system".

:class:`PartForm` has one block of fields for a part of
:mod:`mrfoundry.app.gating_part_record`: a heading, a button to delete the part, the sizes, the
points and the directions. It converts mm and degrees to SI, checks the values with
:mod:`mrfoundry.app.gating_part_geometry` and gives the record and the shape of a part that is
complete. It holds no user-visible text: the panel sets every one.

A field has the name that the record has for it. The points of the line of a runner have the names
that :func:`point_name` gives, and their number changes with :meth:`PartForm.add_point`.

Between the sizes and the points stands what belongs to placing the part with the mouse. The level
of the plane for the clicks is no field of the record: it is in no file, and :meth:`PartForm.state`
leaves it out.
"""

from __future__ import annotations

import math
import re
from collections.abc import Callable, Iterable, Sequence
from typing import Final, cast

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QPalette
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from mrfoundry.app.gating_part_geometry import (
    PartError,
    PartShape,
    check_angle,
    check_coordinate,
    check_direction,
    check_length,
    circle_area_m2,
    level_along_m,
    part_shape,
    section_area_m2,
)
from mrfoundry.app.gating_part_record import (
    FilterPart,
    GatingPart,
    IngatePart,
    PartKind,
    RunnerPart,
    SpruePart,
    Vector3,
)
from mrfoundry.app.input_entries import Allowed, NumberEntry
from mrfoundry.app.riser_panel import _Line
from mrfoundry.core.units import m_to_mm, mm_to_m
from mrfoundry.project import MoldOrientation

__all__ = ["COMPONENTS", "DIRECTIONS", "PartForm", "point_name", "point_number"]

COMPONENTS: Final = ("x", "y", "z")
DIRECTIONS: Final = ("axis", "up", "direction")
"""The fields that hold a direction, which has no unit."""

_DRAFT: Final = "draft_angle_rad"
_SIZES: Final[dict[PartKind, tuple[tuple[str, ...], ...]]] = {
    PartKind.SPRUE: (("top_d_m", "bottom_d_m"), ("height_m",)),
    PartKind.RUNNER: (("width_m", "height_m"), (_DRAFT,)),
    PartKind.INGATE: (
        ("width_m", "height_m"),
        (_DRAFT,),
        ("runner_overlap_m", "casting_overlap_m"),
    ),
    PartKind.FILTER: (("face_width_m", "face_height_m"), ("thickness_m",)),
}
"""The sizes of each part, those of one tuple side by side."""
_VECTORS: Final[dict[PartKind, tuple[str, ...]]] = {
    PartKind.SPRUE: ("bottom_m", "axis"),
    PartKind.RUNNER: ("up",),
    PartKind.INGATE: ("runner_point_m", "casting_point_m", "up"),
    PartKind.FILTER: ("center_m", "direction", "up"),
}
_OF_MOLD_TOP: Final = {
    PartKind.SPRUE: "axis",
    PartKind.RUNNER: "up",
    PartKind.INGATE: "up",
    PartKind.FILTER: "up",
}
"""The direction that a new part takes from the mold top."""
_RECORDS: Final[dict[PartKind, type[GatingPart]]] = {
    PartKind.SPRUE: SpruePart,
    PartKind.RUNNER: RunnerPart,
    PartKind.INGATE: IngatePart,
    PartKind.FILTER: FilterPart,
}
_POINT_RE: Final = re.compile(r"points_m\[([0-9]+)\]")
FEWEST_POINTS: Final = 2


def point_name(index: int) -> str:
    """The name of the point at ``index`` of the line of a runner."""
    return f"points_m[{index}]"


def point_number(name: str) -> int | None:
    """The number, from 1, of the point that has ``name``; ``None`` for any other field."""
    found = _POINT_RE.fullmatch(name)
    return None if found is None else int(found[1]) + 1


class PartForm(QWidget):
    """The fields of one part."""

    changed = Signal()
    edited = Signal()
    """The user changed the text of a field."""
    points_changed = Signal()
    """The user added or deleted a point of the line."""

    def __init__(self, parent: QWidget, kind: PartKind) -> None:
        super().__init__(parent)
        self.kind = kind
        self.shape: PartShape | None = None
        """The shape of the part after :meth:`check`, or ``None`` while it is not complete."""
        self.direction_from: MoldOrientation | None = None
        """The mold top that the direction was filled in from."""
        self.lines: dict[str, _Line] = {}
        """The line that shows the messages of a field, by the name of the field."""
        self.fields: dict[str, tuple[NumberEntry, ...]] = {}
        """One entry for a size, three for a point or a direction."""
        self.heading = QLabel(self)
        font = self.heading.font()
        font.setBold(True)
        self.heading.setFont(font)
        self.delete_button = QPushButton(self)
        top = QHBoxLayout()
        top.addWidget(self.heading, 1)
        top.addWidget(self.delete_button)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addLayout(top)
        for names in _SIZES[kind]:
            entries = [self._size_entry(name) for name in names]
            line = _Line(self, *entries)
            layout.addWidget(line)
            for name, entry in zip(names, entries, strict=True):
                self._register(name, line, (entry,))
        self.area_label = self._note()
        layout.addWidget(self.area_label)
        self.level = NumberEntry(self, to_si=mm_to_m, from_si=m_to_mm, allowed=Allowed.ANY)
        """Of a sprue and a runner: the level of the plane for the clicks."""
        self.level_line = _Line(self, self.level)
        self.level_line.hide()
        self.level.changed.connect(self.changed)
        self.level.edited.connect(self.edited)
        layout.addWidget(self.level_line)
        self.place_button = QPushButton(self)
        self.place_button.setCheckable(True)
        self.place_button.hide()
        layout.addWidget(self.place_button)
        self.place_note = self._note()
        layout.addWidget(self.place_note)
        self._points_layout = QVBoxLayout()
        layout.addLayout(self._points_layout)
        self._point_rows: list[QWidget] = []
        self.point_buttons: list[QPushButton] = []
        """The buttons that delete a point of the line, in the order of the points."""
        self.add_point_button = QPushButton(self)
        self.add_point_button.setVisible(kind is PartKind.RUNNER)
        self.add_point_button.clicked.connect(self._on_add_point)
        layout.addWidget(self.add_point_button)
        self.take_point_button = QPushButton(self)
        """Of an ingate: fills in the point on the casting."""
        self.take_point_button.setVisible(kind is PartKind.INGATE)
        for name in _VECTORS[kind]:
            layout.addWidget(self._vector_line(name))
            if name == "casting_point_m":
                layout.addWidget(self.take_point_button)
        self.direction_note = self._note()
        layout.addWidget(self.direction_note)
        self.part_note = self._note()
        """What the panel says about the part as a whole."""
        layout.addWidget(self.part_note)
        if kind is PartKind.RUNNER:
            for _ in range(FEWEST_POINTS):
                self.add_point()

    # -- fields ------------------------------------------------------------------------

    def _note(self) -> QLabel:
        label = QLabel(self)
        label.setTextFormat(Qt.TextFormat.PlainText)
        label.setWordWrap(True)
        label.hide()
        return label

    def _size_entry(self, name: str) -> NumberEntry:
        if name == _DRAFT:
            return NumberEntry(
                self, to_si=math.radians, from_si=math.degrees, allowed=Allowed.NOT_NEGATIVE
            )
        return NumberEntry(self, to_si=mm_to_m, from_si=m_to_mm)

    def _vector_line(self, name: str) -> _Line:
        entries = tuple(
            NumberEntry(self, allowed=Allowed.ANY)
            if name in DIRECTIONS
            else NumberEntry(self, to_si=mm_to_m, from_si=m_to_mm, allowed=Allowed.ANY)
            for _ in COMPONENTS
        )
        line = _Line(self, *entries, caption=True)
        self._register(name, line, entries)
        return line

    def _register(self, name: str, line: _Line, entries: tuple[NumberEntry, ...]) -> None:
        self.lines[name] = line
        self.fields[name] = entries
        for entry in entries:
            entry.changed.connect(self.changed)
            entry.edited.connect(self.edited)

    @property
    def entries(self) -> tuple[NumberEntry, ...]:
        """Every entry as it stands on the screen."""
        after_points = _VECTORS[self.kind]
        names = [name for name in self.fields if name not in after_points]
        return tuple(entry for name in (*names, *after_points) for entry in self.fields[name])

    def add_point(self) -> None:
        """Add an empty point at the end of the line."""
        index = len(self._point_rows)
        row = QWidget(self)
        layout = QHBoxLayout(row)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self._vector_line(point_name(index)), 1)
        button = QPushButton(row)
        button.clicked.connect(lambda: self._on_delete_point(self.point_buttons.index(button)))
        layout.addWidget(button, 0, Qt.AlignmentFlag.AlignTop)
        self._points_layout.addWidget(row)
        self._point_rows.append(row)
        self.point_buttons.append(button)
        self._allow_deleting()

    def _on_add_point(self) -> None:
        self.add_point()
        self.points_changed.emit()
        self.fields[point_name(len(self._point_rows) - 1)][0].editor.setFocus()

    def _on_delete_point(self, index: int) -> None:
        """Delete the point at ``index``; the later ones move up."""
        # Before the point goes, or the focus lands wherever Qt puts it.
        self.add_point_button.setFocus()
        count = len(self._point_rows)
        lines = [self.lines.pop(point_name(number)) for number in range(count)]
        entries = [self.fields.pop(point_name(number)) for number in range(count)]
        del lines[index], entries[index]
        for number, (line, of_point) in enumerate(zip(lines, entries, strict=True)):
            self.lines[point_name(number)] = line
            self.fields[point_name(number)] = of_point
        row = self._point_rows.pop(index)
        del self.point_buttons[index]
        self._points_layout.removeWidget(row)
        row.hide()
        row.deleteLater()
        self._allow_deleting()
        self.points_changed.emit()

    def _allow_deleting(self) -> None:
        for button in self.point_buttons:
            button.setEnabled(len(self.point_buttons) > FEWEST_POINTS)

    # -- placing with the mouse ----------------------------------------------------------

    @property
    def has_level(self) -> bool:
        """Whether the points of the part can be set in a plane."""
        return self.kind in (PartKind.SPRUE, PartKind.RUNNER)

    @property
    def point_fields(self) -> tuple[str, ...]:
        """The names of the fields that hold a point."""
        return tuple(
            name for name, of in self.fields.items() if len(of) > 1 and name not in DIRECTIONS
        )

    def point_m(self, name: str) -> Vector3 | None:
        """The point in the field ``name``, or ``None`` while it is missing or wrong."""
        point_m = self._values(name)
        if point_m is None or self._field_error(name) is not None:
            return None
        return cast(Vector3, point_m)

    def free_point(self) -> str:
        """The first point of the line that is not set; one is added when all are."""
        for name in self.point_fields:
            if self.point_m(name) is None:
                return name
        self.add_point()
        return point_name(len(self._point_rows) - 1)

    def direction(self) -> Vector3 | None:
        """The direction from the mold top or its replacement, or ``None`` while it is wrong."""
        name = self.direction_field
        vector = self._values(name)
        if vector is None or self._field_error(name) is not None:
            return None
        return cast(Vector3, vector)

    def set_level_of(self, point_m: Vector3, decimal_point: str) -> None:
        """Take the level of ``point_m``; nothing happens without a direction."""
        direction = self.direction()
        if direction is not None:
            self.level.set_value(level_along_m(point_m, direction), decimal_point)

    def show_placing(self, *, available: bool, active: bool, note: str) -> None:
        """Show whether the part can be placed in the 3D view, and whether that is going on."""
        self.level_line.setVisible(available and self.has_level)
        self.place_button.setVisible(available)
        self.place_button.setChecked(active)
        self.place_note.setText(note if active else "")
        self.place_note.setVisible(available and active)
        # A screen reader gets the note with the button.
        self.place_button.setAccessibleDescription(self.place_note.text())
        role = QPalette.ColorRole
        self.heading.setAutoFillBackground(active)
        self.heading.setBackgroundRole(role.Highlight if active else role.NoRole)
        self.heading.setForegroundRole(role.HighlightedText if active else role.NoRole)

    # -- values ------------------------------------------------------------------------

    def show_part(self, part: GatingPart, decimal_point: str) -> None:
        """Fill the fields with ``part``, which has the kind of this form."""
        values = dict(part)
        if isinstance(part, RunnerPart):
            del values["points_m"]
            while len(self._point_rows) < len(part.points_m):
                self.add_point()
            values |= {point_name(index): point for index, point in enumerate(part.points_m)}
        for name, value in values.items():
            self._set(name, value if isinstance(value, tuple) else (value,), decimal_point)
        if isinstance(part, RunnerPart) and part.points_m:
            self.set_level_of(part.points_m[0], decimal_point)

    def set_vector(self, name: str, vector: Vector3, decimal_point: str) -> None:
        """Fill in a point in meters or a direction."""
        self._set(name, vector, decimal_point)

    def _set(self, name: str, values: Iterable[float], decimal_point: str) -> None:
        for entry, value in zip(self.fields[name], values, strict=True):
            entry.set_value(value, decimal_point)

    def take_direction(self, mold_top: MoldOrientation, decimal_point: str) -> None:
        """Fill the direction with that of the mold top."""
        self.direction_from = mold_top
        self._set(self.direction_field, mold_top.up, decimal_point)

    @property
    def direction_field(self) -> str:
        """The field that a new part takes from the mold top."""
        return _OF_MOLD_TOP[self.kind]

    @property
    def has_direction_of_mold_top(self) -> bool:
        """Whether the direction is still the one that :meth:`take_direction` filled in."""
        source = self.direction_from
        entries = self.fields[self.direction_field]
        return source is not None and tuple(entry.value for entry in entries) == source.up

    def state(self) -> object:
        """Everything entered, to tell whether it was saved."""
        return self.kind, tuple((name, *self._texts(name)) for name in sorted(self.fields))

    def _texts(self, name: str) -> tuple[object, ...]:
        return tuple(entry.state() for entry in self.fields[name])

    def _values(self, name: str) -> tuple[float, ...] | None:
        """The values of a field, or ``None`` while one is missing."""
        values = tuple(entry.value for entry in self.fields[name])
        return None if None in values else cast(tuple[float, ...], values)

    def part(self) -> GatingPart | None:
        """The record of the entered values, or ``None`` while one is missing or is no number."""
        values: dict[str, object] = {}
        points: list[tuple[float, ...]] = []
        for name in self.fields:
            entered = self._values(name)
            if entered is None:
                return None
            if point_number(name) is not None:
                points.append(entered)
            else:
                values[name] = entered if len(entered) > 1 else entered[0]
        if self.kind is PartKind.RUNNER:
            values["points_m"] = tuple(points)
        return _RECORDS[self.kind].model_validate(values)

    def area_m2(self) -> float | None:
        """The area of the section that the calculation gives too, once its sizes are entered."""
        names = {
            PartKind.SPRUE: ("bottom_d_m",),
            PartKind.RUNNER: ("width_m", "height_m", _DRAFT),
            PartKind.INGATE: ("width_m", "height_m", _DRAFT),
            PartKind.FILTER: (),
        }[self.kind]
        values = [entered[0] for name in names if (entered := self._values(name)) is not None]
        if not names or len(values) < len(names):
            return None
        try:
            if self.kind is PartKind.SPRUE:
                check_length("bottom_d_m", values[0])
                return circle_area_m2(values[0])
            return section_area_m2(*values)
        except PartError:
            return None

    # -- checks ------------------------------------------------------------------------

    def check(self) -> list[PartError]:
        """Say why the entered values cannot be a part; an empty field is no error here.

        :attr:`shape` is set when nothing is missing and nothing is wrong.
        """
        self.shape = None
        errors = [error for name in self.fields if (error := self._field_error(name)) is not None]
        part = None if errors else self.part()
        if part is not None:
            try:
                self.shape = part_shape(part)
            except PartError as error:
                errors.append(error)
        return errors

    def _field_error(self, name: str) -> PartError | None:
        check: Callable[[str, float], None] = check_coordinate
        if len(self.fields[name]) == 1:
            check = check_angle if name == _DRAFT else check_length
        try:
            if name in DIRECTIONS:
                vector = self._values(name)
                if vector is not None:
                    check_direction(name, cast(Vector3, vector))
                return None
            for entry in self.fields[name]:
                if entry.value is not None:
                    check(name, entry.value)
        except PartError as error:
            return error
        return None

    def entries_of(self, error: PartError) -> Sequence[NumberEntry]:
        """The entries that ``error`` is about."""
        names = list(error.fields)
        if "points_m" in names:
            names.remove("points_m")
            count = len(self._point_rows)
            names += [point_name(index) for index in error.points or range(count)]
        return [entry for name in names for entry in self.fields[name]]
