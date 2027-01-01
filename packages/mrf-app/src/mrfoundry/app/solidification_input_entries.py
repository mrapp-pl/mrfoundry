"""The fields of the form for the inputs of a solidification run.

They build on the fields of :mod:`mrfoundry.app.input_entries`: a label, the widget to enter
the value, and below it a problem or a note, all of which a screen reader gets. Added here are a
text, source keys and a file that give back exactly what was loaded, a list of numbers, a check
box, and the rows of a list whose fields are of different kinds.

**What was loaded stays exact.** A field shows a number with up to 15 significant digits in the unit
of the foundry, and a line edit cannot show every text. As long as a field shows the text that
stands for its loaded value, it gives that value itself and not the one the text would read as.

**What was typed is saved as a person would write it.** A length and a temperature are converted
in decimal arithmetic: 4.9 mm is 0.0049 m and not 0.004900000000000001 m.

The fields hold no user-visible text of their own: the form sets every one.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator, Sequence
from decimal import Decimal
from pathlib import Path
from typing import Final

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QCheckBox, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from mrfoundry.app.input_entries import GROUPED_RE as _GROUPED_RE
from mrfoundry.app.input_entries import SHOWN_DIGITS as _SHOWN_DIGITS
from mrfoundry.app.input_entries import Allowed as _Allowed
from mrfoundry.app.input_entries import ChoiceEntry as _ChoiceEntry
from mrfoundry.app.input_entries import Entry as _Entry
from mrfoundry.app.input_entries import LineEdit as _LineEdit
from mrfoundry.app.input_entries import NumberEntry as _NumberEntry
from mrfoundry.app.input_entries import SourceEntry as _SourceEntry
from mrfoundry.app.input_entries import TextEntry as _TextEntry
from mrfoundry.app.number_text import C_DECIMAL_POINT, localize_number
from mrfoundry.app.numeric_input import parse_decimal
from mrfoundry.core.constants import TODO_SOURCE
from mrfoundry.core.units import (
    CELSIUS_ZERO_K,
    display_zero,
    format_significant,
    m_to_mm,
)
from mrfoundry.solid import Adiabatic, Convection, SymmetryPlane
from mrfoundry.workflow import SourcedValue

__all__ = [
    "ADIABATIC",
    "CONVECTION",
    "SYMMETRY_PLANE",
    "CheckEntry",
    "ConditionEntries",
    "FileEntry",
    "ItemList",
    "ItemRow",
    "KeysEntry",
    "NumberListEntry",
    "SourcedTemperature",
    "TextEntry",
    "length_entry",
    "temperature_entry",
]

CONVECTION: Final = "convection"
ADIABATIC: Final = "adiabatic"
SYMMETRY_PLANE: Final = "symmetry_plane"

_LIST_SEPARATOR: Final = ";"
"""What separates two numbers of a list: a comma is a decimal separator."""


def _typed(number: float) -> Decimal:
    """The number that was typed: the shortest one that reads as the float ``number``."""
    return Decimal(repr(number))


_MM_PER_M: Final = _typed(m_to_mm(1.0))
_CELSIUS_ZERO_K: Final = _typed(CELSIUS_ZERO_K)


def _to_meters(length_mm: float) -> float:
    """As :func:`mrfoundry.core.units.mm_to_m`, without the rounding of the typed number."""
    return float(_typed(length_mm) / _MM_PER_M)


def _to_kelvin(temperature_degc: float) -> float:
    """As :func:`mrfoundry.core.units.degc_to_k`, without the rounding of the typed number.

    Below absolute zero the result is negative, which the form names.
    """
    return float(_typed(temperature_degc) + _CELSIUS_ZERO_K)


def _to_celsius(temperature_k: float) -> float:
    """As :func:`mrfoundry.core.units.k_to_degc`, also for a negative number from a file.

    It starts from the digits of the value in K that a field would show. The digits after them are
    rounding, which near 0 degC would show: 273.34999999999997 K is 0.2 degC.
    """
    return float(Decimal(f"{temperature_k:.{_SHOWN_DIGITS}g}") - _CELSIUS_ZERO_K)


def length_entry(parent: QWidget, allowed: _Allowed, *, required: bool = False) -> _NumberEntry:
    """A length that is entered in mm."""
    return _NumberEntry(
        parent, to_si=_to_meters, from_si=m_to_mm, allowed=allowed, required=required
    )


def temperature_entry(parent: QWidget, *, required: bool = False) -> _NumberEntry:
    """A temperature that is entered in degrees Celsius; its value in K must be above 0."""
    return _NumberEntry(parent, to_si=_to_kelvin, from_si=_to_celsius, required=required)


class TextEntry(_TextEntry):
    """A word or a name; a blank field gives ``None``."""

    def __init__(self, parent: QWidget, *, required: bool = False) -> None:
        super().__init__(parent)
        self.required = required
        self._loaded: str | None = None
        self._loaded_shown = ""

    @property
    def value(self) -> str | None:
        """The loaded text while it stays as shown, else the entered one without outer blanks."""
        if self._loaded is not None and self.edit.text() == self._loaded_shown:
            return self._loaded
        return self.edit.text().strip() or None

    def set_value(self, value: str | None) -> None:
        self._loaded = None
        self._show(value or "")
        self._loaded_shown = self.edit.text()
        self._loaded = value

    @property
    def is_blank(self) -> bool:
        return self.value is None

    def state(self) -> object:
        return self.value


class KeysEntry(_SourceEntry):
    """Source keys that are given back as they were loaded while they stay as shown."""

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self._loaded: tuple[str, ...] | None = None
        self._loaded_shown = ""

    @property
    def keys(self) -> tuple[str, ...]:
        if self._loaded is not None and self.edit.text() == self._loaded_shown:
            return self._loaded
        return super().keys

    def set_keys(self, keys: Sequence[str]) -> None:
        self._loaded = None
        super().set_keys(keys)
        self._loaded_shown = self.edit.text()
        self._loaded = tuple(keys)

    @property
    def is_blank(self) -> bool:
        return not self.keys

    def state(self) -> object:
        return self.keys


def _shown(value: float) -> str:
    """``value`` as a field shows it, with a dot."""
    return format_significant(display_zero(value), _SHOWN_DIGITS)


class NumberListEntry(_TextEntry):
    """Numbers in their SI unit, separated by semicolons."""

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self._loaded: tuple[float, ...] = ()
        self._loaded_shown = ""

    def _parts(self) -> list[str]:
        """The entered numbers with a dot as the decimal separator."""
        if self.is_blank:
            return []
        text = self.edit.text().replace(",", C_DECIMAL_POINT)
        return [part.strip() for part in text.split(_LIST_SEPARATOR)]

    @staticmethod
    def _join(parts: Sequence[str]) -> str:
        return f"{_LIST_SEPARATOR} ".join(parts)

    @property
    def _shows_loaded(self) -> bool:
        return bool(self._loaded) and self._join(self._parts()) == self._loaded_shown

    @property
    def values(self) -> tuple[float, ...] | None:
        """The numbers, or ``None`` when a part of the text is not one."""
        if self._shows_loaded:
            return self._loaded
        # A number that still stands there as it was loaded keeps its digits.
        texts = [_shown(value) for value in self._loaded]
        exact = {
            text: value
            for text, value in zip(texts, self._loaded, strict=True)
            if texts.count(text) == 1
        }
        numbers = [exact.get(part, parse_decimal(part)) for part in self._parts()]
        given = tuple(number for number in numbers if number is not None)
        return given if len(given) == len(numbers) else None

    @property
    def reading(self) -> tuple[str, ...]:
        """How the numbers were read, with a dot, if a separator in them could be misread.

        ``10,20`` is one number, and so is ``1.500``.
        """
        text = self.edit.text()
        values = self.values
        doubtful = "," in text or any(
            _GROUPED_RE.fullmatch(part.strip()) for part in text.split(_LIST_SEPARATOR)
        )
        if values is None or self._shows_loaded or not doubtful:
            return ()
        return tuple(format_significant(value, _SHOWN_DIGITS) for value in values)

    def set_values(self, values: Sequence[float], decimal_point: str) -> None:
        texts = [_shown(value) for value in values]
        self._loaded = tuple(values)
        self._loaded_shown = self._join(texts)
        self._show(localize_number(self._loaded_shown, decimal_point))

    def show_decimal_point(self, decimal_point: str) -> None:
        """Show the numbers with ``decimal_point``; a text that is no list stays as typed."""
        text = localize_number(self._join(self._parts()), decimal_point)
        if self.values is not None and text != self.edit.text():
            self._show(text)

    def state(self) -> object:
        return tuple(self._parts())


class CheckEntry(_Entry):
    """A check box, which is its own label."""

    def __init__(self, parent: QWidget) -> None:
        self.box = QCheckBox(parent)
        super().__init__(parent, self.box)
        self.label.hide()
        self.box.toggled.connect(self.changed)

    def set_label(self, text: str, of: str = "") -> None:
        super().set_label(text, of)
        self.box.setText(text)

    @property
    def is_blank(self) -> bool:
        return False

    def state(self) -> object:
        return self.box.isChecked()


class FileEntry(_Entry):
    """A file that is chosen with the button below the field, which only shows it."""

    def __init__(self, parent: QWidget) -> None:
        self.edit = _LineEdit(parent)
        self.edit.setReadOnly(True)
        super().__init__(parent, self.edit)
        self.button = QPushButton(self)
        layout = self.layout()
        assert isinstance(layout, QVBoxLayout)
        layout.insertWidget(layout.indexOf(self.edit) + 1, self.button)
        self._path: Path | None = None

    @property
    def path(self) -> Path | None:
        return self._path

    def set_path(self, path: Path | None) -> None:
        self._path = path
        # A name that is no valid text is shown with a replacement character.
        shown = "" if path is None else str(path).encode("utf-8", "replace").decode("utf-8")
        self.edit.setText(shown)
        self.edit.end(False)  # show the name of the file, not the first folder
        self.changed.emit()

    def set_button(self, text: str) -> None:
        self.button.setText(text)
        self.button.setAccessibleName(f"{text} {self.name}")

    def set_messages(self, problem: str, note: str, beside: Sequence[str] = ()) -> None:
        super().set_messages(problem, note, beside)
        self.button.setAccessibleDescription(self.editor.accessibleDescription())

    def set_locked(self, locked: bool) -> None:
        super().set_locked(locked)
        self.edit.setReadOnly(True)  # also when it is not locked: the button chooses the file
        self.button.setEnabled(not locked)

    @property
    def is_blank(self) -> bool:
        return self._path is None

    def state(self) -> object:
        return self._path


class SourcedTemperature:
    """A temperature with the field for its source keys next to it."""

    def __init__(self, parent: QWidget) -> None:
        self.number = temperature_entry(parent)
        self.source = KeysEntry(parent)

    def __iter__(self) -> Iterator[_Entry]:
        return iter((self.number, self.source))

    def read(self) -> SourcedValue | None:
        value = self.number.value
        return None if value is None else SourcedValue(value, self.source.keys)

    def show(self, value: SourcedValue | None, decimal_point: str) -> None:
        self.number.set_value(None if value is None else value.value, decimal_point)
        self.source.set_keys(() if value is None else value.source_keys)


class ConditionEntries:
    """The condition on one side of the mold or on the open metal."""

    def __init__(self, parent: QWidget, *, may_cut: bool) -> None:
        kinds = (CONVECTION, ADIABATIC, *((SYMMETRY_PLANE,) if may_cut else ()))
        self.kind = _ChoiceEntry(parent, kinds, required=False)
        self.coefficient = _NumberEntry(parent)
        self.source = KeysEntry(parent)
        self.environment = temperature_entry(parent, required=True)

    def __iter__(self) -> Iterator[_Entry]:
        return iter((self.kind, *self.of_convection))

    @property
    def of_convection(self) -> tuple[_Entry, ...]:
        """The fields that only a convection has."""
        return self.coefficient, self.source, self.environment

    def read(self) -> Adiabatic | Convection | SymmetryPlane | None:
        """The condition of the checked fields, ``None`` without one."""
        match self.kind.choice:
            case None:
                return None
            case "adiabatic":
                return Adiabatic()
            case "symmetry_plane":
                return SymmetryPlane()
        coefficient, environment = self.coefficient.value, self.environment.value
        if coefficient is None or environment is None:
            raise ValueError("a value is missing: the fields were not checked before")
        keys = self.source.keys
        return Convection(coefficient, environment, keys[0] if keys else TODO_SOURCE)

    def show(self, condition: object, decimal_point: str) -> None:
        """Show a condition that the file can hold, or none."""
        convection = condition if isinstance(condition, Convection) else None
        kind = None
        if convection is not None:
            kind = CONVECTION
        elif isinstance(condition, Adiabatic):
            kind = ADIABATIC
        elif isinstance(condition, SymmetryPlane):
            kind = SYMMETRY_PLANE
        self.kind.set_choice(kind)
        self.coefficient.set_value(
            None if convection is None else convection.heat_transfer_coefficient_w_per_m2_k,
            decimal_point,
        )
        self.environment.set_value(
            None if convection is None else convection.environment_temperature_k, decimal_point
        )
        has_source = convection is not None and convection.source != TODO_SOURCE
        self.source.set_keys((convection.source,) if convection and has_source else ())


class ItemRow(QWidget):
    """One item of a list: a heading, a button to remove it, and its fields."""

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.entries: tuple[_Entry, ...] = ()
        self.heading = QLabel(self)
        self.heading.setWordWrap(True)
        self.remove_button = QPushButton(self)
        top = QHBoxLayout()
        top.addWidget(self.heading, 1)
        top.addWidget(self.remove_button)
        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._layout.addLayout(top)

    def _set_entries(self, *entries: _Entry) -> None:
        self.entries = entries
        for entry in entries:
            self._layout.addWidget(entry)

    def set_locked(self, locked: bool) -> None:
        """As :meth:`Entry.set_locked` for every field; the row cannot be removed either."""
        self.remove_button.setEnabled(not locked)
        for entry in self.entries:
            entry.set_locked(locked)


class ItemList[RowT: ItemRow](QWidget):
    """The rows of a list, which can be empty, with a button to add one."""

    changed = Signal()
    count_changed = Signal()
    """The user added or removed a row."""

    def __init__(self, parent: QWidget, row_type: Callable[[QWidget], RowT]) -> None:
        super().__init__(parent)
        self._row_type = row_type
        self.rows: list[RowT] = []
        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self.add_button = QPushButton(self)
        self._layout.addWidget(self.add_button)
        self.add_button.clicked.connect(self._add_by_user)

    def set_count(self, count: int) -> None:
        """Have ``count`` rows; the rows that stay keep their inputs."""
        while len(self.rows) > count:
            self._remove(self.rows[-1])
        while len(self.rows) < count:
            row = self._row_type(self)
            self._layout.insertWidget(len(self.rows), row)
            self.rows.append(row)
            for entry in row.entries:
                entry.changed.connect(self.changed)
            row.remove_button.clicked.connect(lambda _=False, row=row: self._remove_by_user(row))

    def set_locked(self, locked: bool) -> None:
        """Forbid the user to add, change or remove a row, or allow it again."""
        self.add_button.setEnabled(not locked)
        for row in self.rows:
            row.set_locked(locked)

    def remove_rows(self, rows: Sequence[RowT]) -> None:
        """Remove ``rows``; the others keep their inputs."""
        for row in rows:
            self._remove(row)

    def _remove(self, row: RowT) -> None:
        self.rows.remove(row)
        self._layout.removeWidget(row)
        row.hide()
        row.deleteLater()

    def _add_by_user(self) -> None:
        self.set_count(len(self.rows) + 1)
        self.count_changed.emit()
        self.rows[-1].entries[0].editor.setFocus()

    def _remove_by_user(self, row: RowT) -> None:
        # Before the row goes, or Qt puts the focus anywhere: on the row that takes its place, on
        # the one before it, or on the button that adds one.
        index = self.rows.index(row)
        others = self.rows[index + 1 :][:1] or self.rows[:index][-1:]
        (others[0].entries[0].editor if others else self.add_button).setFocus()
        self._remove(row)
        self.count_changed.emit()
