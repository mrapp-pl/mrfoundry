"""The fields of one chill in the panel "Chills".

:class:`ChillForm` has one block of fields for a chill of :mod:`mrfoundry.app.chill_record`: a
heading, a button to delete the chill, its name, its material, the sizes, the turn of a block, the
middle of the contact face and the direction out of the metal. It converts mm and degrees to SI,
checks the values with :mod:`mrfoundry.app.chill_geometry` and gives the record and the shape of a
chill that is complete. It holds no user-visible text: the panel sets every one.

A field has the name that the record has for it.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from typing import Final, cast

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QPalette
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from mrfoundry.app.chill_geometry import ChillShape, ContactPlace, chill_shape
from mrfoundry.app.chill_record import BlockChill, Chill, ChillShapeName, CylinderChill
from mrfoundry.app.gating_part_geometry import (
    PartError,
    check_coordinate,
    check_direction,
    check_length,
)
from mrfoundry.app.gating_part_record import Vector3
from mrfoundry.app.input_entries import Allowed, Entry, NumberEntry, TextEntry
from mrfoundry.app.riser_panel import _Line
from mrfoundry.core.units import m_to_mm, mm_to_m

__all__ = ["COMPONENTS", "ChillForm"]

COMPONENTS: Final = ("x", "y", "z")
_SIZES: Final[dict[ChillShapeName, tuple[tuple[str, ...], ...]]] = {
    "block": (("length_m", "width_m"), ("thickness_m",)),
    "cylinder": (("diameter_m", "length_m"),),
}
"""The sizes of each shape, those of one tuple side by side."""
_RECORDS: Final[dict[ChillShapeName, type[BlockChill | CylinderChill]]] = {
    "block": BlockChill,
    "cylinder": CylinderChill,
}


class ChillForm(QWidget):
    """The fields of one chill."""

    changed = Signal()
    edited = Signal()
    """The user changed the text of a field."""

    def __init__(self, parent: QWidget, kind: ChillShapeName) -> None:
        super().__init__(parent)
        self.kind = kind
        self.shape: ChillShape | None = None
        """The shape of the chill after :meth:`check`, or ``None`` while it is not complete."""
        self._place: ContactPlace | None = None
        """Where the chill was put with the mouse last."""
        self.heading = QLabel(self)
        self.heading.setTextFormat(Qt.TextFormat.PlainText)
        self.heading.setWordWrap(True)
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

        self.name = TextEntry(self)
        self.material = TextEntry(self)
        self.numbers: dict[str, tuple[NumberEntry, ...]] = {
            name: (NumberEntry(self, to_si=mm_to_m, from_si=m_to_mm),)
            for names in _SIZES[kind]
            for name in names
        }
        if kind == "block":
            self.numbers["turn_rad"] = (
                NumberEntry(self, to_si=math.radians, from_si=math.degrees, allowed=Allowed.ANY),
            )
        self.numbers["contact_m"] = tuple(
            NumberEntry(self, to_si=mm_to_m, from_si=m_to_mm, allowed=Allowed.ANY)
            for _ in COMPONENTS
        )
        self.numbers["out"] = tuple(NumberEntry(self, allowed=Allowed.ANY) for _ in COMPONENTS)
        self.fields: dict[str, tuple[Entry, ...]] = {
            "name": (self.name,),
            "material_id": (self.material,),
            **self.numbers,
        }
        """One entry for a text, a size or the turn, three for the point and the direction."""
        self.contact_line = _Line(self, *self.numbers["contact_m"], caption=True)
        self.out_line = _Line(self, *self.numbers["out"], caption=True)
        sizes = [_Line(self, *(self.numbers[name][0] for name in names)) for names in _SIZES[kind]]
        turn = [_Line(self, *self.numbers["turn_rad"])] if kind == "block" else []
        self.place_button = QPushButton(self)
        self.place_button.setCheckable(True)
        self.place_button.hide()
        self.place_note = self._note()
        self.surface_note = self._note()
        """What is known about the surface of the casting where the chill was put."""
        self.far_note = self._note()
        """Why a complete chill is not drawn."""
        texts = _Line(self, self.name, self.material)
        self.lines = (texts, *sizes, *turn, self.contact_line, self.out_line)
        for line in (texts, *sizes):
            layout.addWidget(line)
        layout.addWidget(self.place_button)
        layout.addWidget(self.place_note)
        for line in (*turn, self.contact_line, self.out_line):
            layout.addWidget(line)
        layout.addWidget(self.surface_note)
        layout.addWidget(self.far_note)
        self.entries = tuple(entry for line in self.lines for entry in line.entries)
        """Every entry as it stands on the screen."""
        for entry in self.entries:
            entry.changed.connect(self.changed)
            cast(TextEntry, entry).edited.connect(self.edited)

    def _note(self) -> QLabel:
        label = QLabel(self)
        label.setTextFormat(Qt.TextFormat.PlainText)
        label.setWordWrap(True)
        label.hide()
        return label

    # -- values ------------------------------------------------------------------------

    def show_chill(self, chill: Chill, decimal_point: str) -> None:
        """Fill the fields with ``chill``, which has the shape of this form."""
        self.name.edit.setText(chill.name)
        self.material.edit.setText(chill.material_id)
        for name, entries in self.numbers.items():
            value = getattr(chill, name)
            values = value if isinstance(value, tuple) else (value,)
            for entry, number in zip(entries, values, strict=True):
                entry.set_value(number, decimal_point)

    def set_place(self, place: ContactPlace, decimal_point: str) -> None:
        """Put the contact face on ``place``; the sizes and the turn stay."""
        self._place = place
        for name, vector in (("contact_m", place.point_m), ("out", place.normal)):
            for entry, number in zip(self.numbers[name], vector, strict=True):
                entry.set_value(number, decimal_point)

    @property
    def place(self) -> ContactPlace | None:
        """Where the mouse put the chill, unless its point or direction was changed since."""
        place = self._place
        if place is None:
            return None
        standing = self._values("contact_m"), self._values("out")
        return place if standing == (place.point_m, place.normal) else None

    def contact_point_m(self) -> Vector3 | None:
        """The middle of the contact face, or ``None`` while it is missing or wrong."""
        point_m = self._values("contact_m")
        if point_m is None or self._field_error("contact_m") is not None:
            return None
        return cast(Vector3, point_m)

    def _values(self, name: str) -> tuple[float, ...] | None:
        """The values of a field, or ``None`` while one is missing."""
        values = tuple(entry.value for entry in self.numbers[name])
        return None if None in values else cast(tuple[float, ...], values)

    def chill(self) -> Chill | None:
        """The record of the entered values, or ``None`` while one is missing or is no number."""
        if self.name.is_blank or self.material.is_blank:
            return None
        values: dict[str, object] = {
            "name": self.name.edit.text().strip(),
            "material_id": self.material.edit.text().strip(),
        }
        for name in self.numbers:
            entered = self._values(name)
            if entered is None:
                return None
            values[name] = entered if len(entered) > 1 else entered[0]
        return _RECORDS[self.kind].model_validate(values)

    def state(self) -> object:
        """Everything entered, to tell whether it was saved."""
        return self.kind, tuple(entry.state() for entry in self.entries)

    # -- checks ------------------------------------------------------------------------

    def check(self) -> list[PartError]:
        """Say why the entered values cannot be a chill; an empty field is no error here.

        :attr:`shape` is set when nothing is missing and nothing is wrong.
        """
        self.shape = None
        errors = [error for name in self.numbers if (error := self._field_error(name)) is not None]
        chill = None if errors else self.chill()
        if chill is not None:
            self.shape = chill_shape(chill)
        return errors

    def _field_error(self, name: str) -> PartError | None:
        try:
            if name == "out":
                vector = self._values(name)
                if vector is not None:
                    check_direction(name, cast(Vector3, vector))
            elif name != "turn_rad":
                check: Callable[[str, float], None] = (
                    check_coordinate if name == "contact_m" else check_length
                )
                for entry in self.numbers[name]:
                    if entry.value is not None:
                        check(name, entry.value)
        except PartError as error:
            return error
        return None

    # -- placing with the mouse ----------------------------------------------------------

    def show_placing(self, *, available: bool, active: bool) -> None:
        """Show whether the chill can be placed in the 3D view, and whether that is going on."""
        self.place_button.setVisible(available)
        self.place_button.setChecked(active)
        self.place_note.setVisible(available and active)
        # A screen reader gets the note with the button.
        self.place_button.setAccessibleDescription(self.place_note.text() if active else "")
        role = QPalette.ColorRole
        self.heading.setAutoFillBackground(active)
        self.heading.setBackgroundRole(role.Highlight if active else role.NoRole)
        self.heading.setForegroundRole(role.HighlightedText if active else role.NoRole)
