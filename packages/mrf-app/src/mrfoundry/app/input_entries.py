"""The fields that the forms for an input file share.

An :class:`Entry` is a label, the widget to enter the value, and below it a problem or a note, all
of which a screen reader gets. The gating inputs (:mod:`mrfoundry.app.gating_input_panel`) and the
inputs of a solidification run (:mod:`mrfoundry.app.solidification_input_entries`) are built from
them. What only one of the two forms needs stays in its own module.

**Exact values.** A :class:`NumberEntry` shows up to :data:`SHOWN_DIGITS` significant digits in the
display unit. As long as its text is the one that stands for the value it was given, it gives that
value itself, not the one the text would read as.

**A locked entry** stays readable: its texts keep the colors of normal text, although nothing in it
can be changed (:meth:`Entry.set_locked`).

The fields hold no user-visible text of their own: the form sets every one, so its class is the
context of the translation.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterator, Sequence
from enum import Enum, auto
from typing import Final

from PySide6.QtCore import QEvent, Qt, Signal
from PySide6.QtGui import QPalette, QWheelEvent
from PySide6.QtWidgets import QComboBox, QLabel, QLayout, QLineEdit, QVBoxLayout, QWidget

from mrfoundry.app.number_text import C_DECIMAL_POINT, localize_number
from mrfoundry.app.numeric_input import parse_decimal
from mrfoundry.app.side_panel import plain_tool_tip
from mrfoundry.core.constants import BIBTEX_KEY_PATTERN, is_placeholder_key
from mrfoundry.core.units import display_zero, format_significant

__all__ = [
    "GROUPED_RE",
    "SHOWN_DIGITS",
    "Allowed",
    "ChoiceEntry",
    "Entry",
    "LineEdit",
    "NumberEntry",
    "SourceEntry",
    "TextEntry",
    "in_layout_order",
]

SHOWN_DIGITS = 15
"""Significant digits of a shown number: as many as every float keeps (``sys.float_info.dig``)."""
_MIN_EDIT_CHARS = 8
_MAX_EDIT_CHARS = 24
"""A field is at least as wide as its text, up to this many digits; then the tool tip has it."""
_HINT_CHARS = 17
"""Characters ``x`` that ``QLineEdit.sizeHint`` makes room for, besides its margins."""
_FRACTION_DECIMALS = 6
"""Decimals of a flow fraction that decide whether it is above 1: enough for a typing error."""

_KEY_RE: Final = re.compile(BIBTEX_KEY_PATTERN)
_KEY_SEPARATOR: Final = ","
"""What separates two source keys: a comma only. Blanks around a key are left out.

A blank inside a key stays in it, so a source typed as words is named as no valid key.
"""
GROUPED_RE: Final = re.compile(r"[-+\u2212]?[1-9][0-9]{0,2}[.,][0-9]{3}")
"""A number whose decimal separator could be meant as a thousands separator, such as ``7,000``."""


class Allowed(Enum):
    """Which numbers a field accepts."""

    ANY = auto()
    POSITIVE = auto()
    NOT_NEGATIVE = auto()
    ABOVE_0_TO_1 = auto()
    FRACTION = auto()
    """As above, but the last digits are left to the calculation, which tolerates rounding."""

    def holds(self, value: float) -> bool:
        match self:
            case Allowed.ANY:
                return True
            case Allowed.POSITIVE:
                return value > 0.0
            case Allowed.NOT_NEGATIVE:
                return value >= 0.0
            case Allowed.ABOVE_0_TO_1:
                return 0.0 < value <= 1.0
            case Allowed.FRACTION:
                return value > 0.0 and round(value, _FRACTION_DECIMALS) <= 1.0


def _same(value: float) -> float:
    """The conversion of a quantity that is entered in its SI unit."""
    return value


class LineEdit(QLineEdit):
    """Line edit that is wide enough for its text, up to :data:`_MAX_EDIT_CHARS` digits."""

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.textChanged.connect(self._fit)
        self._fit()

    def _fit(self) -> None:
        metrics = self.fontMetrics()
        margins = self.sizeHint().width() - _HINT_CHARS * metrics.horizontalAdvance("x")
        digit = metrics.horizontalAdvance("0")
        text = metrics.horizontalAdvance(self.text()) + digit  # and the cursor
        widest = _MAX_EDIT_CHARS * digit
        self.setMinimumWidth(margins + min(max(text, _MIN_EDIT_CHARS * digit), widest))
        self.setToolTip(plain_tool_tip(self.text()) if text > widest else "")

    def changeEvent(self, event: QEvent) -> None:
        super().changeEvent(event)
        if event.type() in (QEvent.Type.FontChange, QEvent.Type.StyleChange):
            self._fit()


class _ChoiceBox(QComboBox):
    """Combo box as wide as its longest entry, which the mouse wheel does not change.

    The panel scrolls with the wheel: a choice under the pointer must not change on the way.
    """

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToContents)

    def wheelEvent(self, event: QWheelEvent) -> None:
        event.ignore()


class Entry(QWidget):
    """One input: its label, the widget to enter it, and below it a problem or a note."""

    changed = Signal()
    _is_locked = False

    def __init__(self, parent: QWidget, editor: QWidget) -> None:
        super().__init__(parent)
        self.editor = editor
        self.label = QLabel(self)
        self.label.setTextFormat(Qt.TextFormat.PlainText)
        self.label.setWordWrap(True)
        self.label.setBuddy(editor)
        self.problem_label = QLabel(self)
        self.problem_label.setTextFormat(Qt.TextFormat.PlainText)
        self.problem_label.setWordWrap(True)
        font = self.problem_label.font()
        font.setBold(True)
        self.problem_label.setFont(font)
        self.problem_label.hide()
        self.note_label = QLabel(self)
        self.note_label.setTextFormat(Qt.TextFormat.PlainText)
        self.note_label.setWordWrap(True)
        self.note_label.hide()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.label)
        layout.addWidget(editor)
        layout.addWidget(self.problem_label)
        layout.addWidget(self.note_label)
        layout.addStretch(1)

    def set_label(self, text: str, of: str = "") -> None:
        """Set the label; ``of`` says what it belongs to where the label alone does not."""
        self.label.setText(text)
        self.editor.setAccessibleName(f"{of}: {text}" if of else text)

    @property
    def name(self) -> str:
        """The label with what it belongs to, which no other entry shares."""
        return self.editor.accessibleName()

    @property
    def problem(self) -> str:
        """What is wrong with the input, or an empty text."""
        return self.problem_label.text()

    @property
    def note(self) -> str:
        """What the user should know about an accepted input, or an empty text."""
        return self.note_label.text()

    def set_messages(self, problem: str, note: str, beside: Sequence[str] = ()) -> None:
        """Show ``problem`` and ``note`` below the input, and give both to a screen reader.

        ``beside`` are the texts about the input that labels of the panel show: the screen reader
        gets them too.
        """
        if (problem, note) != (self.problem, self.note):
            self.problem_label.setText(problem)
            self.note_label.setText(note)
        description = " ".join(filter(None, (problem, note, *beside)))
        if description != self.editor.accessibleDescription():
            self.editor.setAccessibleDescription(description)
        self.problem_label.setVisible(bool(problem))
        self.note_label.setVisible(bool(note))

    def set_locked(self, locked: bool) -> None:
        """Forbid the user every change of the input, which stays readable, or allow it again.

        The text of a locked line edit can still be selected with the mouse and copied; Tab passes
        it by like a disabled widget.
        """
        self._is_locked = locked
        if isinstance(self.editor, QLineEdit):
            self.editor.setReadOnly(locked)
            policy = Qt.FocusPolicy.ClickFocus if locked else Qt.FocusPolicy.StrongFocus
            self.editor.setFocusPolicy(policy)
        else:
            self.editor.setEnabled(not locked)
        self._show_lock()

    def _show_lock(self) -> None:
        """Give the editor its colors: if it is locked, normal text on the color of the window."""
        colors = QPalette()  # without a color of its own the editor has those of the application
        if self._is_locked:
            normal, roles = self.palette(), QPalette.ColorRole
            active, disabled = QPalette.ColorGroup.Active, QPalette.ColorGroup.Disabled
            if isinstance(self.editor, QLineEdit):
                colors.setColor(roles.Base, normal.color(active, roles.Window))
                colors.setColor(roles.Text, normal.color(active, roles.WindowText))
            else:
                for role in (roles.WindowText, roles.Text, roles.ButtonText):
                    colors.setColor(disabled, role, normal.color(active, role))
        self.editor.setPalette(colors)

    def changeEvent(self, event: QEvent) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.Type.PaletteChange and self._is_locked:
            self._show_lock()

    @property
    def is_blank(self) -> bool:
        raise NotImplementedError

    def state(self) -> object:
        """What was entered, equal for equal inputs in every UI language."""
        raise NotImplementedError


class TextEntry(Entry):
    """An input typed into a line edit."""

    edited = Signal()
    """The user changed the text, not the program."""

    def __init__(self, parent: QWidget) -> None:
        self.edit = LineEdit(parent)
        super().__init__(parent, self.edit)
        self.edit.textChanged.connect(self.changed)
        self.edit.textEdited.connect(lambda: self.edited.emit())

    @property
    def is_blank(self) -> bool:
        return not self.edit.text().strip()

    def state(self) -> object:
        return self.edit.text().strip()

    def _show(self, text: str) -> None:
        self.edit.setText(text)
        self.edit.setCursorPosition(0)


class NumberEntry(TextEntry):
    """A number, entered in a display unit and given in SI.

    Args:
        to_si: Converts the entered number to SI.
        from_si: Converts an SI value to the display unit.
        allowed: The accepted numbers.
        required: Whether an empty field is a missing value.
    """

    def __init__(
        self,
        parent: QWidget,
        *,
        to_si: Callable[[float], float] = _same,
        from_si: Callable[[float], float] = _same,
        allowed: Allowed = Allowed.POSITIVE,
        required: bool = True,
    ) -> None:
        super().__init__(parent)
        self._to_si = to_si
        self._from_si = from_si
        self.allowed = allowed
        self.required = required
        self._set_value: float | None = None
        self._set_text: str | None = None

    def _plain_text(self) -> str:
        """The entered text with a dot as the decimal separator."""
        return self.edit.text().strip().replace(",", C_DECIMAL_POINT)

    def state(self) -> object:
        return self._plain_text()

    @property
    def _shows_set_value(self) -> bool:
        """Whether the text is the one that stands for the value of :meth:`set_value`."""
        return self._set_value is not None and self._plain_text() == self._set_text

    @property
    def other_reading(self) -> tuple[str, str] | None:
        """The typed number as it was read, and as it reads with a thousands separator.

        Both are in the display unit, with a dot as the decimal separator. ``None`` when the text
        has one reading only, stands for a value that was not typed, or when the field would not
        accept the other reading.
        """
        text = self.edit.text().strip()
        entered = parse_decimal(text)
        if entered is None or self._shows_set_value or GROUPED_RE.fullmatch(text) is None:
            return None
        grouped = parse_decimal(text.replace(",", "").replace(C_DECIMAL_POINT, ""))
        if grouped is None or not self.allowed.holds(grouped):
            return None
        return format_significant(entered, SHOWN_DIGITS), format_significant(grouped, SHOWN_DIGITS)

    @property
    def value(self) -> float | None:
        """The SI value, or ``None`` for an empty field or a text that is not a number."""
        if self._shows_set_value:
            return self._set_value
        entered = parse_decimal(self.edit.text())
        return None if entered is None else self._to_si(entered)

    def set_value(self, value: float | None, decimal_point: str) -> None:
        """Show the SI ``value``; :attr:`value` gives it back exactly while it stays shown."""
        self._set_value = value
        self._set_text = (
            None
            if value is None
            else format_significant(display_zero(self._from_si(value)), SHOWN_DIGITS)
        )
        self._show(localize_number(self._set_text or "", decimal_point))

    def show_decimal_point(self, decimal_point: str) -> None:
        """Show a number with ``decimal_point``; a text that is no number stays as typed."""
        text = localize_number(self._plain_text(), decimal_point)
        if self.value is not None and text != self.edit.text():
            self._show(text)


class SourceEntry(TextEntry):
    """The source keys of a value, separated by commas only; none is allowed."""

    @property
    def keys(self) -> tuple[str, ...]:
        parts = (part.strip() for part in self.edit.text().split(_KEY_SEPARATOR))
        return tuple(part for part in parts if part)

    @property
    def names_a_source(self) -> bool:
        """Whether a key is given that does not only stand for "no source", such as ``TODO``."""
        return not all(is_placeholder_key(key) for key in self.keys)

    @property
    def wrong_key(self) -> str | None:
        """The first entered key that cannot be one, such as ``TODO(source)``."""
        return next((key for key in self.keys if _KEY_RE.fullmatch(key) is None), None)

    def set_keys(self, keys: Sequence[str]) -> None:
        self._show(", ".join(keys))


class ChoiceEntry(Entry):
    """One of several words; the first item stands for none of them."""

    def __init__(self, parent: QWidget, choices: Sequence[str], *, required: bool = True) -> None:
        self.box = _ChoiceBox(parent)
        super().__init__(parent, self.box)
        self.choices = tuple(choices)
        self.required = required
        self.box.addItems([""] * (1 + len(self.choices)))
        self.box.currentIndexChanged.connect(self.changed)

    @property
    def choice(self) -> str | None:
        index = self.box.currentIndex()
        return self.choices[index - 1] if index > 0 else None

    def set_choice(self, choice: str | None) -> None:
        self.box.setCurrentIndex(0 if choice is None else 1 + self.choices.index(choice))

    def set_texts(self, none: str, text_of: Callable[[str], str]) -> None:
        for index, text in enumerate([none, *map(text_of, self.choices)]):
            self.box.setItemText(index, text)

    @property
    def is_blank(self) -> bool:
        return self.choice is None

    def state(self) -> object:
        return self.choice


def in_layout_order(layout: QLayout) -> Iterator[QWidget]:
    """The widgets of ``layout`` as they stand on the screen, each before those inside it."""
    for index in range(layout.count()):
        item = layout.itemAt(index)
        if item is None:
            continue
        widget, inner = item.widget(), item.layout()
        if widget is not None:
            yield widget
            inner = widget.layout()
        if inner is not None:
            yield from in_layout_order(inner)
