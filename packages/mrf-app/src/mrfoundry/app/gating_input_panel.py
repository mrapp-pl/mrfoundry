"""Dock widget for the inputs of a gating calculation (ADR 0016).

:class:`GatingInputPanel` lets the engineer enter every field of
:class:`~mrfoundry.workflow.gating.GatingInputs`, and saves and loads them as the TOML file of
:mod:`mrfoundry.app.gating_input_file`. It calculates nothing, and nothing is stored in the
project. Lengths are entered in mm, areas in cm² and volumes in cm³; the conversions to SI happen
here (rule 1). The other quantities are entered in the units that the result panel shows them in.

A value that the engineer has to give starts empty and is named as missing: the panel knows no
density, loss coefficient, gravity, ratio or limit of its own.

What is checked where
---------------------

A field is checked as it is typed, and the problem stands below it: a missing value, a text that is
not a number, a sign or an order of two values that the calculation refuses, a source key that
cannot be one. The panel does not repeat the checks that belong to the calculation alone: whether
the flow split adds up to 1, whether the gating ratio agrees with its system type, and everything
that needs the casting. The caller shows those errors.

A comma and a dot are both the decimal separator, so ``7,000`` is 7. A typed number that could also
have a thousands separator is accepted, and a note below the field says what it was read as. The
note is no problem: the inputs can be saved and calculated.

The mold top of the two levels
------------------------------

The two levels are heights along the mold top, so after a change of the mold top the same numbers
mean other places. The window tells the panel the mold top and where the casting lies along it
(:meth:`GatingInputPanel.set_mold_top`). The panel remembers for which mold top the levels were
entered. For another one it says so and gives no inputs, until a level is edited or the user
confirms the levels with a button. It never changes a level by itself.

A saved file names the mold top that the levels were entered for, so the same holds for a file that
is loaded for another one, also in a later session. The levels of a file that does not name it are
taken as levels along the present mold top, unless the panel knows them from an earlier one.

What the window does
--------------------

The window calculates (:attr:`GatingInputPanel.calculation_requested`) and tells the panel whether
it can (:meth:`GatingInputPanel.set_calculation_state`). It offers the height of the parting plane
for an empty gate level (:meth:`GatingInputPanel.set_offered_gate_level`); the panel then says below
the field that this height is taken. It also places the ingates in the 3D view
(:attr:`GatingInputPanel.placing_requested`) and keeps their markers and the rows here the same.

Exact values
------------

A field shows up to 15 significant digits, so a loaded value such as ``0.1 + 0.2`` does not end in
rounding noise. As long as the text of a field is the one that stands for the loaded value, the
field gives that value itself, not the one the text would read as. Loading a file and saving it
again therefore changes no value.

Values of the foundry profile
-----------------------------

With a loaded foundry profile (:meth:`GatingInputPanel.set_profile`) the panel offers the values
that fit above the fields that they belong to. The engineer picks each one, and can choose a mold
type of the profile, which is no input and only selects what is offered;
:mod:`mrfoundry.app.gating_profile_picker` has the rules.

Saving over a file
------------------

The file is meant to be written by hand too, and a save writes the whole text anew. So the panel
asks before it replaces a file when that would lose something the file dialog does not tell: what
another program changed in the file of the panel since it was loaded or saved, or comments that the
panel did not write. It asks once for all of them, and also when it cannot read the file to find
out. The file of the open project, whatever its name, and a name that ends in ``.mrcast``, the
suffix of a project, are refused before any question, also through a link.
"""

from __future__ import annotations

import errno
import itertools
import logging
import math
import re
import tomllib
from collections.abc import Callable, Iterator, Sequence
from enum import Enum, auto
from pathlib import Path
from typing import Final, cast, get_args

from PySide6.QtCore import QCoreApplication, QEvent, Qt, QTimer, Signal
from PySide6.QtGui import QWheelEvent
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDockWidget,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLayout,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from mrfoundry.app.cli_gating import _same_file
from mrfoundry.app.error_texts import describe_error, plain_box_text
from mrfoundry.app.file_suffix import file_suffix
from mrfoundry.app.gating_input_file import (
    GatingInputFile,
    GatingInputFileError,
    _text,
    read_gating_input_file,
    same_mold_top,
    write_gating_input_file,
)
from mrfoundry.app.gating_profile_offers import OfferedValue
from mrfoundry.app.gating_profile_picker import OfferBox, ProfilePicker
from mrfoundry.app.gating_profile_values import FilterCriteria
from mrfoundry.app.number_text import C_DECIMAL_POINT, localize_number
from mrfoundry.app.numeric_input import parse_decimal
from mrfoundry.app.parting_range import parting_height_text
from mrfoundry.app.path_checks import path_exists
from mrfoundry.app.project_file_name import writes_to_project_name
from mrfoundry.app.project_panel import mold_top_label
from mrfoundry.app.report_export import OutputIsProjectFileError
from mrfoundry.app.side_panel import (
    SelectableLabel,
    WrapAnywhereLabel,
    fit_width_to_body,
    plain_tool_tip,
    set_scrollable_body,
)
from mrfoundry.core.constants import BIBTEX_KEY_PATTERN, is_placeholder_key
from mrfoundry.core.profile import (
    POUR_TIME_UNIT,
    EffectiveHeadMethod,
    MassBasis,
    MoldClass,
    Profile,
    SystemType,
)
from mrfoundry.core.tables import PiecewiseLinearTable
from mrfoundry.core.units import (
    cm2_to_m2,
    cm3_to_m3,
    display_zero,
    format_significant,
    m2_to_cm2,
    m3_to_cm3,
    m_to_mm,
    mm_to_m,
)
from mrfoundry.core.validity import ValidityRange
from mrfoundry.project import MoldOrientation
from mrfoundry.workflow import (
    ChartPourTime,
    FilterInput,
    GatingInputs,
    GatingRatioInput,
    IngateInput,
    LossCoefficientInput,
    ManualPourTime,
    PourTimeInput,
    PourTimeMethod,
    SourcedValue,
    SqrtMassPourTime,
    VelocityLimitInput,
)

__all__ = ["GatingInputPanel"]

_log = logging.getLogger(__name__)

_PANEL_MIN_WIDTH_PX = 320
_WRAP_WIDTH_PX = 260
"""A word wider than this, such as a file name, breaks at any character."""
_SHOWN_DIGITS = 15
"""Significant digits of a shown number: as many as every float keeps (``sys.float_info.dig``)."""
_COMPARED_DIGITS = 12
"""Significant digits that tell two levels apart: a conversion changes only later ones."""
_MIN_EDIT_CHARS = 8
_MAX_EDIT_CHARS = 24
"""A field is at least as wide as its text, up to this many digits; then the tool tip has it."""
_HINT_CHARS = 17
"""Characters ``x`` that ``QLineEdit.sizeHint`` makes room for, besides its margins."""
_MIN_INGATES = 1
_MIN_CHART_POINTS = 2
_FILE_SUFFIX = ".toml"
_FRACTION_DECIMALS = 6
"""Decimals of a flow fraction that decide whether it is above 1: enough for a typing error."""

_KEY_RE: Final = re.compile(BIBTEX_KEY_PATTERN)
_KEY_SEPARATOR: Final = ","
"""What separates two source keys: a comma only. Blanks around a key are left out.

A blank inside a key stays in it, so a source typed as words is named as no valid key.
"""
_GROUPED_RE: Final = re.compile(r"[-+\u2212]?[1-9][0-9]{0,2}[.,][0-9]{3}")
"""A number whose decimal separator could be meant as a thousands separator, such as ``7,000``."""
_COUNT_RE: Final = re.compile(r"[0-9]{1,9}")
_MAX_COUNT = 999_999_999
"""The largest count that :data:`_COUNT_RE` reads, far above what a calculation accepts."""
_VERIFIED, _NOT_VERIFIED = "verified", "not_verified"

_TOML_STRING_OR_COMMENT_RE: Final = re.compile(
    r"""
    \"{3}(?:\\.|[^\\])*?\"{3,5}   # multi-line basic string; it may end with two quotes of its own
    | \'{3}.*?\'{3,5}              # multi-line literal string
    | "(?:\\.|[^"\\\n])*"        # basic string
    | '[^'\n]*'                   # literal string
    | (?P<comment>\#[^\r\n]*)
    """,
    re.DOTALL | re.VERBOSE,
)
"""A ``#`` inside a string starts no comment, so the strings of a TOML text are matched too."""


class _Unreadable(str):
    """Why a file that is there cannot be read."""


class _Replace(Enum):
    """The answer to whether a file may be replaced."""

    YES = auto()
    CANCEL = auto()
    OTHER_FILE = auto()


def _leads_to_project_name(path: Path) -> bool:
    """As :func:`writes_to_project_name`; ``False`` for a path that cannot be a file at all."""
    try:
        return writes_to_project_name(path)
    except ValueError:
        return False  # a NUL character in the path: writing fails too, and says why


def _project_error(path: Path, project: Path) -> Exception | None:
    """Why a save to ``path`` could replace the file ``project``, which need not exist (any more).

    An existing file is not known to be another one when ``project`` cannot be checked, for example
    without access to its folder.
    """
    try:
        path_exists(path)
    except OSError:
        return None  # the path itself cannot be checked: writing fails too, and says why
    try:
        return OutputIsProjectFileError() if _same_file(path, project) else None
    except OSError as error:
        return error
    except ValueError:
        return None  # a NUL character in the path: writing fails too, and says why


def _present_bytes(path: Path) -> bytes | _Unreadable | None:
    """The content of the file ``path``, or ``None`` without a file there that could be lost."""
    try:
        return path.read_bytes()
    except (FileNotFoundError, NotADirectoryError, IsADirectoryError):
        return None
    except OSError as error:
        if error.errno == errno.ENAMETOOLONG:  # no such file can exist
            return None
        return _Unreadable(error.strerror or str(error))
    except ValueError:  # a NUL character in the path: writing fails too, and says why
        return None


def _is_same_file(first: Path, second: Path) -> bool:
    """Whether two paths name the same file, also through a link."""
    try:
        return first == second or first.samefile(second)
    except OSError:
        return False


def _toml_comments(text: str) -> set[str]:
    """The comments of a TOML text, each from its ``#`` to the end of the line.

    In a text that is not valid TOML the strings cannot be told, so every ``#`` counts.
    """
    try:
        tomllib.loads(text)
    except (ValueError, RecursionError):
        return {comment.rstrip() for comment in re.findall(r"#[^\r\n]*", text)}
    matches = _TOML_STRING_OR_COMMENT_RE.finditer(text)
    return {comment.rstrip() for match in matches if (comment := match["comment"]) is not None}


class _Allowed(Enum):
    """Which numbers a field accepts."""

    ANY = auto()
    POSITIVE = auto()
    NOT_NEGATIVE = auto()
    ABOVE_0_TO_1 = auto()
    FRACTION = auto()
    """As above, but the last digits are left to the calculation, which tolerates rounding."""

    def holds(self, value: float) -> bool:
        match self:
            case _Allowed.ANY:
                return True
            case _Allowed.POSITIVE:
                return value > 0.0
            case _Allowed.NOT_NEGATIVE:
                return value >= 0.0
            case _Allowed.ABOVE_0_TO_1:
                return 0.0 < value <= 1.0
            case _Allowed.FRACTION:
                return value > 0.0 and round(value, _FRACTION_DECIMALS) <= 1.0


def _same(value: float) -> float:
    """The conversion of a quantity that is entered in its SI unit."""
    return value


# ---------------------------------------------------------------------------
# Widgets
# ---------------------------------------------------------------------------


class _LineEdit(QLineEdit):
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


class _Entry(QWidget):
    """One input: its label, the widget to enter it, and below it a problem or a note."""

    changed = Signal()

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

    @property
    def is_blank(self) -> bool:
        raise NotImplementedError

    def state(self) -> object:
        """What was entered, equal for equal inputs in every UI language."""
        raise NotImplementedError


class _TextEntry(_Entry):
    """An input typed into a line edit."""

    edited = Signal()
    """The user changed the text, not the program."""

    def __init__(self, parent: QWidget) -> None:
        self.edit = _LineEdit(parent)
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


class _NumberEntry(_TextEntry):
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
        allowed: _Allowed = _Allowed.POSITIVE,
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
        if entered is None or self._shows_set_value or _GROUPED_RE.fullmatch(text) is None:
            return None
        grouped = parse_decimal(text.replace(",", "").replace(C_DECIMAL_POINT, ""))
        if grouped is None or not self.allowed.holds(grouped):
            return None
        return format_significant(entered, _SHOWN_DIGITS), format_significant(
            grouped, _SHOWN_DIGITS
        )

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
            else format_significant(display_zero(self._from_si(value)), _SHOWN_DIGITS)
        )
        self._show(localize_number(self._set_text or "", decimal_point))

    def show_decimal_point(self, decimal_point: str) -> None:
        """Show a number with ``decimal_point``; a text that is no number stays as typed."""
        text = localize_number(self._plain_text(), decimal_point)
        if self.value is not None and text != self.edit.text():
            self._show(text)


class _CountEntry(_TextEntry):
    """A whole number of at least 1."""

    @property
    def value(self) -> int | None:
        text = self.edit.text().strip()
        if _COUNT_RE.fullmatch(text) is None or int(text) < 1:
            return None
        return int(text)

    def set_value(self, value: int | None) -> None:
        self._show("" if value is None else str(value))


class _SourceEntry(_TextEntry):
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


class _ChoiceEntry(_Entry):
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


class _SourcedEntries:
    """A number with the field for its source keys next to it."""

    def __init__(
        self,
        parent: QWidget,
        *,
        allowed: _Allowed = _Allowed.POSITIVE,
        required: bool = True,
    ) -> None:
        self.number = _NumberEntry(parent, allowed=allowed, required=required)
        self.source = _SourceEntry(parent)

    def __iter__(self) -> Iterator[_Entry]:
        return iter((self.number, self.source))

    def read(self) -> SourcedValue:
        return SourcedValue(_given(self.number.value), self.source.keys)

    def show(self, value: SourcedValue | None, decimal_point: str) -> None:
        self.number.set_value(None if value is None else value.value, decimal_point)
        self.source.set_keys(() if value is None else value.source_keys)


class _Row(QWidget):
    """One item of a list, such as an ingate: a heading, a button to remove it, its entries."""

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.entries: tuple[_NumberEntry, ...] = ()
        self.heading = QLabel(self)
        self.heading.setWordWrap(True)
        self.remove_button = QPushButton(self)
        top = QHBoxLayout()
        top.addWidget(self.heading, 1)
        top.addWidget(self.remove_button)
        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._layout.addLayout(top)

    def _set_entries(self, *entries: _NumberEntry, side_by_side: bool = False) -> None:
        self.entries = entries
        if not side_by_side:
            for entry in entries:
                self._layout.addWidget(entry)
            return
        line = QHBoxLayout()
        for entry in entries:
            line.addWidget(entry, 1)
        self._layout.addLayout(line)


class _IngateRow(_Row):
    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.point = tuple(
            _NumberEntry(self, to_si=mm_to_m, from_si=m_to_mm, allowed=_Allowed.ANY)
            for _ in range(3)
        )
        self.area = _NumberEntry(self, to_si=cm2_to_m2, from_si=m2_to_cm2, required=False)
        self.split = _NumberEntry(self, allowed=_Allowed.FRACTION, required=False)
        self._set_entries(*self.point, self.area, self.split)


class _ChartRow(_Row):
    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.mass = _NumberEntry(self, allowed=_Allowed.NOT_NEGATIVE)
        self.pour_time = _NumberEntry(self)
        self._set_entries(self.mass, self.pour_time, side_by_side=True)


class _RiserRow(_Row):
    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.volume = _NumberEntry(self, to_si=cm3_to_m3, from_si=m3_to_cm3)
        self._set_entries(self.volume)


class _RowList[RowT: _Row](QWidget):
    """The rows of a list with a button to add one; it never has fewer than ``at_least``."""

    changed = Signal()
    edited = Signal()
    """The user changed the text of a field."""
    count_changed = Signal()
    """The user added or removed a row."""

    def __init__(self, parent: QWidget, row_type: Callable[[QWidget], RowT], at_least: int) -> None:
        super().__init__(parent)
        self._row_type = row_type
        self._at_least = at_least
        self.rows: list[RowT] = []
        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self.add_button = QPushButton(self)
        self._layout.addWidget(self.add_button)
        self.add_button.clicked.connect(self._add_by_user)
        self.set_count(at_least)

    def set_count(self, count: int) -> None:
        """Have ``count`` rows; the rows that stay keep their inputs."""
        while len(self.rows) > max(count, self._at_least):
            self._remove(self.rows[-1])
        while len(self.rows) < count:
            self._add()
        self._update_remove_buttons()

    def _add(self) -> None:
        row = self._row_type(self)
        self._layout.insertWidget(len(self.rows), row)
        self.rows.append(row)
        for entry in row.entries:
            entry.changed.connect(self.changed)
            entry.edited.connect(self.edited)
        row.remove_button.clicked.connect(lambda: self._remove_by_user(row))

    def _remove(self, row: RowT) -> None:
        self.rows.remove(row)
        self._layout.removeWidget(row)
        row.hide()
        row.deleteLater()

    def _update_remove_buttons(self) -> None:
        for row in self.rows:
            row.remove_button.setEnabled(len(self.rows) > self._at_least)

    def remove(self, index: int) -> None:
        """Remove the row at ``index``, or only its inputs when the list needs the row."""
        row = self.rows[index]
        if len(self.rows) > self._at_least:
            self._remove(row)
            self._update_remove_buttons()
            return
        for entry in row.entries:
            entry.set_value(None, C_DECIMAL_POINT)

    def _add_by_user(self) -> None:
        self.set_count(len(self.rows) + 1)
        self.count_changed.emit()
        self.changed.emit()
        self.rows[-1].entries[0].editor.setFocus()

    def _remove_by_user(self, row: RowT) -> None:
        # Before the row goes, or the focus lands wherever Qt puts it: on the row that takes its
        # place, or on the one before it.
        index = self.rows.index(row)
        others = self.rows[index + 1 :] or self.rows[:index]
        last = index == len(self.rows) - 1
        if others:
            others[-1 if last else 0].entries[0].editor.setFocus()
        else:
            self.add_button.setFocus()
        self._remove(row)
        self._update_remove_buttons()
        self.count_changed.emit()
        self.changed.emit()


def _in_layout_order(layout: QLayout) -> Iterator[QWidget]:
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
            yield from _in_layout_order(inner)


def _given[ValueT](value: ValueT | None) -> ValueT:
    """``value`` of a field that was checked before."""
    if value is None:
        raise ValueError("a value is missing: the fields were not checked before")
    return value


def _three(entries: Sequence[_NumberEntry]) -> tuple[float, float, float]:
    first, second, third = (_given(entry.value) for entry in entries)
    return first, second, third


# ---------------------------------------------------------------------------
# Panel
# ---------------------------------------------------------------------------


class GatingInputPanel(QDockWidget):
    """Dock widget to enter, save and load the inputs of a gating calculation.

    The window asks :meth:`maybe_save_changes` before it closes: closing the panel only hides it,
    and the inputs stay. Every user-visible string is set in :meth:`retranslate_ui`, except the
    problems and notes of the fields, which :meth:`_check_entries` sets.
    """

    inputs_changed = Signal()
    """An input changed: the user or the window changed it, or a file was loaded."""
    calculation_requested = Signal()
    """The user pressed the button that calculates."""
    placing_requested = Signal(bool)
    """The user wants to start or to stop placing the ingates in the 3D view."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("gatingInputPanel")
        self.setAllowedAreas(
            Qt.DockWidgetArea.LeftDockWidgetArea | Qt.DockWidgetArea.RightDockWidgetArea
        )
        self._path: Path | None = None
        self._file_bytes: bytes | _Unreadable | None = None
        """The content of the file when it was loaded or saved last."""
        self._changed_outside = False
        """Whether a save found the file changed by another program and has not replaced it."""
        self._loading = False
        self._offered_gate_level_m: float | None = None
        self._mold_top: MoldOrientation | None = None
        self._casting_range_m: tuple[float, float] | None = None
        self._levels_mold_top: MoldOrientation | None = None
        """The mold top that the levels were entered for, ``None`` if there was none."""
        self._file_mold_top: MoldOrientation | None = None
        """The mold top that the file of the inputs names, ``None`` if it names none."""
        self._levels: tuple[str, str] = ("", "")
        self._file_levels: tuple[str, str] = ("", "")
        """The levels as they were loaded or saved last."""
        self._former_levels: dict[tuple[str, str], MoldOrientation] = {}
        """Levels that were there when the mold top changed or that came from a file that names one,
        with the one they were right for."""
        # The widths depend on the font, which the fields get after the panel.
        self._font_timer = QTimer(self)
        self._font_timer.setSingleShot(True)
        self._font_timer.setInterval(0)
        self._font_timer.timeout.connect(self._fit_width)
        self._focus_timer = QTimer(self)
        self._focus_timer.setSingleShot(True)
        self._focus_timer.setInterval(0)
        self._focus_timer.timeout.connect(self._show_focused)
        self.decimal_point: Callable[[], str] = lambda: C_DECIMAL_POINT
        """Decimal separator of the UI language (set by the window); a dot by default."""
        self.project_path: Callable[[], Path | None] = lambda: None
        """The file of the open project (set by the window), which a save must not replace."""

        body = QWidget(self)
        body.setMinimumWidth(_PANEL_MIN_WIDTH_PX)
        self._body_layout = QVBoxLayout(body)
        self.stored_label = self._selectable_label(body)
        self.file_label = WrapAnywhereLabel(body)
        self.file_label.wrap_width_px = _WRAP_WIDTH_PX
        self._body_layout.addWidget(self.file_label)
        self.load_button = QPushButton(body)
        self.save_button = QPushButton(body)
        self._body_layout.addWidget(self.load_button)
        self._body_layout.addWidget(self.save_button)
        self.status_label = self._selectable_label(body)
        self.calculate_button = QPushButton(body)
        self.calculate_button.setEnabled(False)
        self._body_layout.addWidget(self.calculate_button)
        self.calculate_label = self._selectable_label(body)
        self.calculate_label.hide()

        self.levels_heading = self._section(body)
        self.levels_note = self._selectable_label(body)
        self.levels_check_label = self._selectable_label(body)
        font = self.levels_check_label.font()
        font.setBold(True)
        self.levels_check_label.setFont(font)
        self.levels_check_label.hide()
        self.confirm_levels_button = QPushButton(body)
        self.confirm_levels_button.hide()
        self._body_layout.addWidget(self.confirm_levels_button)
        self.gate_level = _NumberEntry(
            body, to_si=mm_to_m, from_si=m_to_mm, allowed=_Allowed.ANY, required=False
        )
        self.metal_level = _NumberEntry(body, to_si=mm_to_m, from_si=m_to_mm, allowed=_Allowed.ANY)
        self.mold_class = _ChoiceEntry(body, get_args(MoldClass))
        self._add(self.gate_level)
        self.gate_level_note = self._wrapped_label(body)
        self._add(self.metal_level, self.mold_class)

        self.metal_heading = self._section(body)
        self.density_liquid = _SourcedEntries(body)
        self.density_solid = _SourcedEntries(body)
        self.gravity = _SourcedEntries(body)
        self.gating_mass = _NumberEntry(body, allowed=_Allowed.NOT_NEGATIVE)
        self._add(*self.density_liquid, *self.density_solid, *self.gravity, self.gating_mass)

        self._profile_picker = ProfilePicker(self, _WRAP_WIDTH_PX)
        self.profile_heading = self._section(body)
        self.profile_label = WrapAnywhereLabel(body)
        self.profile_label.wrap_width_px = _WRAP_WIDTH_PX
        self._body_layout.addWidget(self.profile_label)
        self.mold_type_box = self._profile_picker.add_mold_type_box(body)
        self._body_layout.addWidget(self.mold_type_box)

        self.loss_heading = self._section(body)
        self.loss_offer = self._add_offer(body)
        self.loss = _SourcedEntries(body, allowed=_Allowed.ABOVE_0_TO_1)
        self.loss_min = _NumberEntry(body, allowed=_Allowed.ANY, required=False)
        self.loss_max = _NumberEntry(body, allowed=_Allowed.ANY, required=False)
        self.head_method = _ChoiceEntry(body, get_args(EffectiveHeadMethod), required=False)
        self._add(*self.loss, self.loss_min, self.loss_max, self.head_method)

        self.pour_time_heading = self._section(body)
        self.pour_time_offer = self._add_offer(body)
        self.pour_time_method = _ChoiceEntry(body, tuple(PourTimeMethod))
        self._add(self.pour_time_method)
        self.pour_time_note = self._wrapped_label(body)
        self.coefficient = _SourcedEntries(body)
        self.coefficient_basis = _ChoiceEntry(body, get_args(MassBasis))
        self._add(*self.coefficient, self.coefficient_basis)
        self.chart_points = _RowList(body, _ChartRow, _MIN_CHART_POINTS)
        self._body_layout.addWidget(self.chart_points)
        self.chart_source = _SourceEntry(body)
        self.chart_basis = _ChoiceEntry(body, get_args(MassBasis))
        self._add(self.chart_source, self.chart_basis)
        self.manual_time = _NumberEntry(body)
        self._add(self.manual_time)

        self.ratio_heading = self._section(body)
        self.ratio_offer = self._add_offer(body)
        self.ratio = (_NumberEntry(body), _NumberEntry(body), _NumberEntry(body))
        self.ratio_source = _SourceEntry(body)
        self.system_type = _ChoiceEntry(body, get_args(SystemType))
        self._add(*self.ratio, self.ratio_source, self.system_type)

        self.velocity_heading = self._section(body)
        self.velocity_offer = self._add_offer(body)
        self.velocity_limit = _SourcedEntries(body)
        self.verified = _ChoiceEntry(body, (_VERIFIED, _NOT_VERIFIED))
        self._add(*self.velocity_limit, self.verified)

        self.ingates_heading = self._section(body)
        self.ingates_note = self._wrapped_label(body)
        self.place_button = QPushButton(body)
        self.place_button.setCheckable(True)
        self.place_button.hide()
        self._body_layout.addWidget(self.place_button)
        self.place_note = self._wrapped_label(body)
        self.place_note.hide()
        self.ingates = _RowList(body, _IngateRow, _MIN_INGATES)
        self._body_layout.addWidget(self.ingates)

        self.risers_heading = self._section(body)
        self.risers = _RowList(body, _RiserRow, 0)
        self._body_layout.addWidget(self.risers)

        self.filters_heading = self._section(body)
        self.filter_offer = self._add_offer(body)
        self.filters_check = QCheckBox(body)
        self._body_layout.addWidget(self.filters_check)
        self.filters_note = self._wrapped_label(body)
        self.filter_count = _CountEntry(body)
        self.filter_capacity = _SourcedEntries(body, required=False)
        self.filter_ratio = _SourcedEntries(body, required=False)
        self._add(self.filter_count, *self.filter_capacity, *self.filter_ratio)
        self._body_layout.addStretch(1)

        self.scroll_area = set_scrollable_body(self, body)
        self.load_button.clicked.connect(self.load_dialog)
        self.save_button.clicked.connect(self.save_dialog)
        self.calculate_button.clicked.connect(lambda: self.calculation_requested.emit())
        self.place_button.clicked.connect(self.placing_requested)
        self.confirm_levels_button.clicked.connect(self.confirm_levels)
        for level in (self.gate_level, self.metal_level):  # before _on_changed tells the window
            level.changed.connect(self._on_level_changed)
        self.mold_type_box.chosen_by_user.connect(self._refresh)  # no input changed
        self.filters_check.toggled.connect(self._on_changed)
        for entry in self._fixed_entries():
            entry.changed.connect(self._on_changed)
            if isinstance(entry, _TextEntry):
                entry.edited.connect(self._focus_timer.start)
        for rows in (self.chart_points, self.ingates, self.risers):
            rows.changed.connect(self._on_changed)
            rows.edited.connect(self._focus_timer.start)
            rows.count_changed.connect(self._on_rows_changed)
        self._set_tab_order()
        self._saved_state = self._state()
        self.retranslate_ui()

    def _add(self, *entries: _Entry) -> None:
        for entry in entries:
            self._body_layout.addWidget(entry)

    def _add_offer(self, body: QWidget) -> OfferBox:
        box = self._profile_picker.add_box(body)
        self._body_layout.addWidget(box)
        return box

    def _wrapped_label(self, body: QWidget) -> QLabel:
        return self._add_text(QLabel(body))

    def _selectable_label(self, body: QWidget) -> SelectableLabel:
        """A text that can be selected, and that Tab reaches while it shows something."""
        return self._add_text(SelectableLabel(body))

    def _add_text[LabelT: QLabel](self, label: LabelT) -> LabelT:
        label.setTextFormat(Qt.TextFormat.PlainText)
        label.setWordWrap(True)
        self._body_layout.addWidget(label)
        return label

    def _section(self, body: QWidget) -> QLabel:
        """A heading; what is added next stands below it."""
        self._body_layout.addSpacing(self._body_layout.spacing())
        label = self._wrapped_label(body)
        font = label.font()
        font.setBold(True)
        font.setUnderline(True)
        label.setFont(font)
        return label

    # -- entries -----------------------------------------------------------------------

    def _fixed_entries(self) -> list[_Entry]:
        """Every entry outside the lists, from top to bottom, also a hidden one."""
        return [
            self.gate_level,
            self.metal_level,
            self.mold_class,
            *self.density_liquid,
            *self.density_solid,
            *self.gravity,
            self.gating_mass,
            *self.loss,
            self.loss_min,
            self.loss_max,
            self.head_method,
            self.pour_time_method,
            *self.coefficient,
            self.coefficient_basis,
            self.chart_source,
            self.chart_basis,
            self.manual_time,
            *self.ratio,
            self.ratio_source,
            self.system_type,
            *self.velocity_limit,
            self.verified,
            self.filter_count,
            *self.filter_capacity,
            *self.filter_ratio,
        ]

    def _row_entries(self) -> list[_NumberEntry]:
        lists = (self.chart_points.rows, self.ingates.rows, self.risers.rows)
        return [entry for rows in lists for row in rows for entry in row.entries]

    def _unused_entries(self) -> set[_Entry]:
        """The entries of the pour time methods that are not chosen and of an absent filter."""
        method = self.pour_time_method.choice
        unused: set[_Entry] = set()
        if method != PourTimeMethod.SQRT_MASS:
            unused |= {*self.coefficient, self.coefficient_basis}
        if method != PourTimeMethod.CHART:
            unused |= {self.chart_source, self.chart_basis}
            unused |= {entry for row in self.chart_points.rows for entry in row.entries}
        if method != PourTimeMethod.MANUAL:
            unused.add(self.manual_time)
        if not self.filters_check.isChecked():
            unused |= {self.filter_count, *self.filter_capacity, *self.filter_ratio}
        return unused

    def _state(self, *, in_file: bool = False) -> object:
        """Everything entered, to tell whether it was saved.

        With ``in_file`` the fields that a file does not hold, those of a pour time method that is
        not chosen and of an absent filter, count as empty.
        """
        left_out = self._unused_entries() if in_file else set()

        def state(entry: _Entry) -> object:
            return None if entry in left_out or entry.is_blank else entry.state()

        chart = [tuple(map(state, row.entries)) for row in self.chart_points.rows]
        if self.pour_time_method.choice != PourTimeMethod.CHART and not any(map(any, chart)):
            chart = []  # empty rows of a method that is not chosen are no input
        return (
            tuple(map(state, self._fixed_entries())),
            tuple(chart),
            tuple(
                tuple(tuple(map(state, row.entries)) for row in rows)
                for rows in (self.ingates.rows, self.risers.rows)
            ),
            self.filters_check.isChecked(),
        )

    def _on_rows_changed(self) -> None:
        self._retranslate_rows()
        self._set_tab_order()
        self._focus_timer.start()

    def _set_tab_order(self) -> None:
        """Let Tab follow the panel down: Qt puts a new row after everything else.

        A selectable text that is empty now gets its place too, for when it shows something.
        """
        stops = [
            widget
            for widget in _in_layout_order(self._body_layout)
            if widget.focusPolicy() & Qt.FocusPolicy.TabFocus or isinstance(widget, SelectableLabel)
        ]
        for before, after in itertools.pairwise(stops):
            QWidget.setTabOrder(before, after)

    def _show_focused(self) -> None:
        """Scroll to the field that has the focus, with what stands below it."""
        # A widget that was added or shown just now gets its place first.
        QCoreApplication.sendPostedEvents(None, QEvent.Type.LayoutRequest)
        focused = self.focusWidget()
        body = self.scroll_area.widget()
        if focused is not None and body is not None and body.isAncestorOf(focused):
            entry = focused.parentWidget()
            if isinstance(entry, _Entry):
                self.scroll_area.ensureWidgetVisible(entry)
            self.scroll_area.ensureWidgetVisible(focused)

    def _on_changed(self) -> None:
        if self._loading:
            return
        self._loading = True
        try:
            self._profile_picker.drop_changed_keys()
        finally:
            self._loading = False
        self._refresh()
        self.inputs_changed.emit()

    def _on_level_changed(self) -> None:
        levels = self._levels_read()
        edited = levels != self._levels and not self._loading
        # While no mold top is chosen, a level that is still that of the file keeps its mold top.
        from_file = any(
            now and now == before for now, before in zip(levels, self._file_levels, strict=True)
        )
        if edited and (self._mold_top is not None or not from_file):
            self._levels_mold_top = self._mold_top
        self._levels = levels

    def _levels_read(self) -> tuple[str, str]:
        """The levels as numbers: equal for two ways to write one, such as ``200`` and ``200.0``."""

        def read(entry: _NumberEntry) -> str:
            value = entry.value
            if value is None:
                return str(entry.state())
            return format_significant(display_zero(m_to_mm(value)), _COMPARED_DIGITS)

        return read(self.gate_level), read(self.metal_level)

    def _refresh(self) -> None:
        """Show the fields in use, their problems and the state of the file."""
        unused = self._unused_entries()
        for entry in self._fixed_entries():
            entry.setVisible(entry not in unused)
        self.chart_points.setVisible(self.pour_time_method.choice == PourTimeMethod.CHART)
        self._check_entries()
        self.levels_note.setText(self.levels_note_text())
        self.levels_check_label.setText(self.levels_check_text())
        self.levels_check_label.setVisible(self.levels_need_check)
        if not self.levels_need_check and self._confirm_levels_has_focus():
            # Qt would pass the focus of the hidden button to the next field, and select its text.
            self.scroll_area.setFocus()
        self.confirm_levels_button.setVisible(self.levels_need_check)
        self.gate_level_note.setText(self.gate_level_note_text())
        self.gate_level_note.setVisible(self.takes_offered_gate_level)
        self.confirm_levels_button.setAccessibleDescription(self.levels_check_text())
        self.file_label.set_full_text(self.file_text())
        self.status_label.setText(self.status_text())
        self._profile_picker.refresh()
        self.profile_label.set_full_text(self._profile_picker.text())
        self._fit_width()

    def _fit_width(self) -> None:
        fit_width_to_body(self.scroll_area)

    # -- checks ------------------------------------------------------------------------

    def _check_entries(self) -> None:
        """Write next to every entry in use what is missing or wrong, and how it was read."""
        problems = self._problems()
        unused = self._unused_entries()
        for entry in (*self._fixed_entries(), *self._row_entries()):
            note = "" if entry in unused else self._reading_note(entry)
            entry.set_messages(problems.get(entry, ""), note, self._texts_beside(entry))

    def _texts_beside(self, entry: _Entry) -> tuple[str, ...]:
        """The texts about ``entry`` that labels of the panel show now, the nearest one first."""
        if entry is self.gate_level:
            offered = self.gate_level_note_text() if self.takes_offered_gate_level else ""
            return offered, self.levels_check_text()
        if entry is self.metal_level:
            return (self.levels_check_text(),)
        if entry is self.pour_time_method:
            return (self.pour_time_note.text(),)
        # The first field of an ingate, which gets the focus when a row is added or removed.
        if any(entry is row.entries[0] for row in self.ingates.rows):
            return (self.ingates_note.text(),)
        return ()

    def _reading_note(self, entry: _Entry) -> str:
        """What a typed number was read as, if it could have a thousands separator."""
        reading = entry.other_reading if isinstance(entry, _NumberEntry) else None
        if reading is None:
            return ""
        value, grouped = reading
        return self.tr(
            "Read as {value}. Type {grouped} without a separator if that is meant."
        ).format(value=localize_number(value, self.decimal_point()), grouped=grouped)

    def _problems(self) -> dict[_Entry, str]:
        """The entries in use that are missing or wrong, each with a sentence that says why."""
        unused = self._unused_entries()
        problems: dict[_Entry, str] = {}
        for entry in (*self._fixed_entries(), *self._row_entries()):
            text = "" if entry in unused else self._entry_problem(entry)
            if text:
                problems[entry] = text
        for entry, text in self._relation_problems():
            if entry not in unused:
                problems.setdefault(entry, text)
        return problems

    def _entry_problem(self, entry: _Entry) -> str:
        """What is wrong with ``entry`` by itself."""
        if isinstance(entry, _SourceEntry):
            wrong = entry.wrong_key
            if wrong is None:
                return ""
            return self.tr("{key} is not a valid source key.").format(key=wrong)
        if isinstance(entry, _ChoiceEntry):
            return self.tr("Missing: choose one.") if entry.required and entry.is_blank else ""
        if isinstance(entry, _CountEntry):
            if entry.is_blank:
                return self._missing_text()
            if entry.value is None:
                return self.tr("Must be a whole number, 1 or more.")
            return ""
        if not isinstance(entry, _NumberEntry):
            raise TypeError(f"unknown entry {entry!r}")
        if entry.is_blank:
            if entry is self.gate_level:
                if self.takes_offered_gate_level:
                    return ""
                return self.tr("Missing. The file can be saved without it, but not calculated.")
            return self._missing_text() if entry.required else ""
        value = entry.value
        if value is None:
            return self.tr(
                "Not a number. Type digits with a comma or a dot as the decimal separator, and "
                "no blanks."
            )
        if entry.allowed.holds(value):
            return ""
        up_to_one = self.tr("Must be greater than 0 and at most 1.")
        texts = {
            _Allowed.POSITIVE: self.tr("Must be greater than 0."),
            _Allowed.NOT_NEGATIVE: self.tr("Must not be negative."),
            _Allowed.ABOVE_0_TO_1: up_to_one,
            _Allowed.FRACTION: up_to_one,
        }
        return texts[entry.allowed]

    def _missing_text(self) -> str:
        return self.tr("Missing.")

    def _relation_problems(self) -> Iterator[tuple[_Entry, str]]:
        """What is wrong with an entry because of what another one holds."""
        gate, metal = self.gate_level.value, self.metal_level.value
        if self.takes_offered_gate_level:
            gate = self._offered_gate_level_m
        if gate is not None and metal is not None and metal <= gate:
            yield self.metal_level, self.tr("Must be above the reference gate level.")

        low, high = self.loss_min, self.loss_max
        if low.is_blank != high.is_blank:
            missing = low if low.is_blank else high
            yield missing, self.tr("Missing: give both ends of the validity range or none.")
        if low.value is not None and high.value is not None and high.value < low.value:
            yield high, self.tr("Must not be below the start of the range.")

        masses = [row.mass for row in self.chart_points.rows]
        for before, after in itertools.pairwise(masses):
            if before.value is None or after.value is None:
                continue
            if after.value <= before.value:
                yield after, self.tr("Must be above the mass of the point before it.")
            elif not math.isfinite(after.value - before.value):  # no table can hold the two
                yield after, self.tr("Too far from the mass of the point before it.")

        if self.verified.choice == _VERIFIED and not self.velocity_limit.source.names_a_source:
            yield (
                self.velocity_limit.source,
                self.tr("Missing: a verified limit needs the key of its source."),
            )

        rows = self.ingates.rows
        if any(not row.area.is_blank for row in rows):
            for row in rows:
                if row.area.is_blank:
                    yield row.area, self.tr("Missing: give an area for every ingate or for none.")
        if any(not row.split.is_blank for row in rows):
            for row in rows:
                if row.split.is_blank:
                    yield (
                        row.split,
                        self.tr("Missing: give a fraction for every ingate or for none."),
                    )

        criteria = (self.filter_capacity, self.filter_ratio)
        for criterion in criteria:
            if criterion.number.is_blank and not criterion.source.is_blank:
                yield criterion.number, self.tr("Missing: a source is given, but no value.")
        if all(criterion.number.is_blank for criterion in criteria):
            yield (
                self.filter_capacity.number,
                self.tr(
                    "Missing: give the filter capacity, the ratio of the filter area to the choke "
                    "area, or both."
                ),
            )

    # -- state -------------------------------------------------------------------------

    @property
    def path(self) -> Path | None:
        """The file the inputs were loaded from or saved to last, or ``None``."""
        return self._path

    @property
    def is_modified(self) -> bool:
        """Whether something was entered that is in no file."""
        return (
            self._state() != self._saved_state or self._mold_top_is_unsaved or self._changed_outside
        )

    @property
    def _mold_top_is_unsaved(self) -> bool:
        """Whether the file names another mold top than the one the levels are right for now."""
        return (
            self._file_mold_top is not None
            and self._levels_mold_top is not None
            and not same_mold_top(self._file_mold_top, self._levels_mold_top)
        )

    @property
    def _only_left_out_is_unsaved(self) -> bool:
        """Whether all that is in no file is what a file cannot hold: saving does not help."""
        return (
            self.is_modified
            and self._state(in_file=True) == self._saved_state
            and not self._mold_top_is_unsaved
            and not self._changed_outside
        )

    def inputs(self) -> GatingInputs | None:
        """The inputs of the calculation, or ``None`` while a value is missing or wrong.

        Also ``None`` while :attr:`levels_need_check`. :attr:`takes_offered_gate_level` tells where
        their gate level comes from.
        """
        if self.levels_need_check or self._problems():
            return None
        return self._content(self._path or Path()).to_inputs(
            gate_level_if_absent_m=self._offered_gate_level_m
        )

    @property
    def takes_offered_gate_level(self) -> bool:
        """Whether the gate level is empty and the offered one is taken for it."""
        return self.gate_level.is_blank and self._offered_gate_level_m is not None

    def set_offered_gate_level(self, level_m: float | None) -> None:
        """Take ``level_m``, the height of the parting plane, while the gate level is empty.

        It is never written into the field or a file. ``None`` offers nothing: an empty gate level
        is then a missing value.
        """
        if level_m != self._offered_gate_level_m:
            self._offered_gate_level_m = level_m
            self._refresh()

    def set_mold_top(
        self, mold_top: MoldOrientation | None, casting_range_m: tuple[float, float] | None
    ) -> None:
        """Take the mold top and the lowest and highest point of the casting along it.

        Levels entered before any mold top was chosen are taken as levels along the first one.
        """
        if (mold_top, casting_range_m) == (self._mold_top, self._casting_range_m):
            return
        if mold_top != self._mold_top and self._has_level and self._levels_mold_top is not None:
            self._former_levels[self._levels] = self._levels_mold_top
        self._mold_top, self._casting_range_m = mold_top, casting_range_m
        if self._levels_mold_top is None or not self._has_level:
            self._levels_mold_top = mold_top
        self._refresh()

    @property
    def _has_level(self) -> bool:
        return not (self.gate_level.is_blank and self.metal_level.is_blank)

    @property
    def levels_need_check(self) -> bool:
        """Whether a level was entered for another mold top and is not confirmed for this one."""
        return (
            self._has_level
            and self._mold_top is not None
            and self._levels_mold_top is not None
            and not same_mold_top(self._levels_mold_top, self._mold_top)
        )

    def confirm_levels(self) -> None:
        """Take the entered levels as right for the present mold top.

        The focus of the button, which hides, goes to the one that calculates if that is enabled.
        """
        had_focus = self._confirm_levels_has_focus()
        self._levels_mold_top = self._mold_top
        self._former_levels.pop(self._levels, None)
        self._on_changed()  # the window enables the button that calculates, or not
        if had_focus and self.calculate_button.isEnabled():
            self.calculate_button.setFocus()
            self._focus_timer.start()

    def _confirm_levels_has_focus(self) -> bool:
        # Not hasFocus(), which also needs the window to be active.
        return self.window().focusWidget() is self.confirm_levels_button

    def set_profile(
        self, profile: Profile | None, alloy_id: str | None, casting_volume_m3: float | None
    ) -> None:
        """Offer the values of ``profile`` for the alloy of the project and this casting.

        ``None`` for the profile offers nothing; for the others it is not known. The fields stay
        as they are.
        """
        if self._profile_picker.set_source(profile, alloy_id, casting_volume_m3):
            self._refresh()

    def show_profile_value(self, value: OfferedValue) -> tuple[_SourceEntry, ...]:
        """Put ``value`` into its fields; return the source fields that belong to it.

        The fields of another pour time method keep what was entered. Call
        :meth:`profile_value_shown` afterwards.
        """
        point = self.decimal_point()
        self._loading = True
        try:
            match value:
                case LossCoefficientInput():
                    self._show_loss_coefficient(value, point)
                    return (self.loss.source,)
                case SqrtMassPourTime():
                    self.pour_time_method.set_choice(PourTimeMethod.SQRT_MASS)
                    self._show_coefficient(value, point)
                    return (self.coefficient.source,)
                case ChartPourTime():
                    self.pour_time_method.set_choice(PourTimeMethod.CHART)
                    self._show_chart(value, point)
                    return (self.chart_source,)
                case GatingRatioInput():
                    self._show_ratio(value, point)
                    return (self.ratio_source,)
                case VelocityLimitInput():
                    self._show_velocity_limit(value, point)
                    return (self.velocity_limit.source,)
                case FilterCriteria():
                    self.filters_check.setChecked(True)
                    self.filter_capacity.show(value.capacity_kg_per_m2, point)
                    self.filter_ratio.show(value.filter_to_choke_ratio, point)
                    return (self.filter_capacity.source, self.filter_ratio.source)
        finally:
            self._loading = False

    def profile_value_shown(self) -> None:
        """Bring the rest of the panel in line with a value that was picked from the profile."""
        self._after_rows_changed_outside(relabel=True)

    def set_calculation_state(self, enabled: bool, reason: str) -> None:
        """Enable the button that calculates, and show ``reason`` why it cannot (or no text)."""
        self.calculate_button.setEnabled(enabled)
        self.calculate_label.setText(reason)
        self.calculate_label.setVisible(bool(reason))

    def set_editable(self, editable: bool) -> None:
        """Let the user change the inputs, or not while the window loads another casting."""
        body = self.scroll_area.widget()
        if body is not None:
            body.setEnabled(editable)

    def set_placing_state(self, *, available: bool, active: bool) -> None:
        """Show whether ingates can be placed in the 3D view, and whether that is going on."""
        self.place_button.setVisible(available)
        self.place_button.setChecked(active)
        self.place_note.setVisible(available and active)
        self._describe_place_button()

    def _describe_place_button(self) -> None:
        """Give the note about the placing to a screen reader while it is shown."""
        note = "" if self.place_note.isHidden() else self.place_note.text()
        self.place_button.setAccessibleDescription(note)

    # -- ingate points -----------------------------------------------------------------

    @property
    def ingate_points_m(self) -> tuple[tuple[float, float, float] | None, ...]:
        """The point of every ingate in model coordinates, ``None`` where one is not complete."""
        points: list[tuple[float, float, float] | None] = []
        for row in self.ingates.rows:
            x_m, y_m, z_m = (entry.value for entry in row.point)
            if x_m is None or y_m is None or z_m is None:
                points.append(None)
            else:
                points.append((x_m, y_m, z_m))
        return tuple(points)

    def set_ingate_point(self, number: int, point_m: tuple[float, float, float]) -> None:
        """Give the ingate ``number`` (from 1) the point ``point_m``; add it if there is none yet.

        The fields give back exactly these coordinates, although they show fewer digits. The other
        inputs of the ingate stay.
        """
        added = number > len(self.ingates.rows)
        self._loading = True
        try:
            if added:
                self.ingates.set_count(number)
            for entry, value_m in zip(self.ingates.rows[number - 1].point, point_m, strict=True):
                entry.set_value(value_m, self.decimal_point())
        finally:
            self._loading = False
        self._after_rows_changed_outside(relabel=added)

    def remove_ingate(self, number: int) -> None:
        """Remove the ingate ``number`` (from 1); the only one stays, without its inputs."""
        self._loading = True
        try:
            self.ingates.remove(number - 1)
        finally:
            self._loading = False
        self._after_rows_changed_outside(relabel=True)

    def _after_rows_changed_outside(self, *, relabel: bool) -> None:
        if relabel:
            self._retranslate_rows()
            self._set_tab_order()
        self._on_changed()

    def clear(self) -> None:
        """Empty every field and forget the file, without a question about unsaved changes."""
        self._loading = True
        try:
            for rows in (self.chart_points, self.ingates, self.risers):
                rows.set_count(0)  # keeps the rows that the list needs
            for entry in (*self._fixed_entries(), *self._row_entries()):
                match entry:
                    case _NumberEntry():
                        entry.set_value(None, C_DECIMAL_POINT)
                    case _CountEntry():
                        entry.set_value(None)
                    case _SourceEntry():
                        entry.set_keys(())
                    case _ChoiceEntry():
                        entry.set_choice(None)
            self.filters_check.setChecked(False)
        finally:
            self._loading = False
        self._path = None
        self._file_bytes = None
        self._changed_outside = False
        self._file_mold_top = None
        self._file_levels = ("", "")
        self._levels_mold_top = self._mold_top
        self._former_levels.clear()
        self._profile_picker.forget()
        self._saved_state = self._state()
        self._set_tab_order()
        self.scroll_area.verticalScrollBar().setValue(0)
        self._on_changed()

    def _save_problems(self) -> list[_Entry]:
        """The entries that keep the inputs from being saved, from top to bottom.

        The file may lack a gate level.
        """
        problems = self._problems()
        return [
            widget
            for widget in _in_layout_order(self._body_layout)
            if isinstance(widget, _Entry)
            and widget in problems
            and not (widget is self.gate_level and widget.is_blank)
        ]

    def _content(self, path: Path) -> GatingInputFile:
        """The checked inputs as the content of the file ``path``."""
        valid_range = None
        if not self.loss_min.is_blank:
            valid_range = ValidityRange(
                min=_given(self.loss_min.value), max=_given(self.loss_max.value), unit="1"
            )
        loss = self.loss.read()
        filters = None
        if self.filters_check.isChecked():
            filters = FilterInput(
                count=_given(self.filter_count.value),
                capacity_kg_per_m2=self._optional(self.filter_capacity),
                filter_to_choke_ratio=self._optional(self.filter_ratio),
            )
        rows = self.ingates.rows
        return GatingInputFile(
            path=path,
            gate_level_m=self.gate_level.value,
            metal_level_m=_given(self.metal_level.value),
            density_liquid_kg_per_m3=self.density_liquid.read(),
            density_solid_kg_per_m3=self.density_solid.read(),
            gating_mass_kg=_given(self.gating_mass.value),
            loss_coefficient=LossCoefficientInput(
                value=loss.value,
                source_keys=loss.source_keys,
                valid_range=valid_range,
                effective_head_method=cast(EffectiveHeadMethod | None, self.head_method.choice),
            ),
            gravity_m_per_s2=self.gravity.read(),
            mold_class=_given(self.mold_class.choice),
            pour_time=self._pour_time(),
            gating_ratio=GatingRatioInput(
                ratio=_three(self.ratio),
                system_type=_given(self.system_type.choice),
                source_keys=self.ratio_source.keys,
            ),
            velocity_limit=VelocityLimitInput(
                velocity_limit_m_per_s=self.velocity_limit.read(),
                verified=self.verified.choice == _VERIFIED,
            ),
            ingates=tuple(
                IngateInput(
                    point_m=_three(row.point),
                    area_m2=row.area.value,
                )
                for row in rows
            ),
            riser_volumes_m3=tuple(_given(row.volume.value) for row in self.risers.rows),
            flow_split=(
                None if rows[0].split.is_blank else tuple(_given(row.split.value) for row in rows)
            ),
            filters=filters,
            mold_top=self._levels_mold_top,
        )

    @staticmethod
    def _optional(entries: _SourcedEntries) -> SourcedValue | None:
        return None if entries.number.is_blank else entries.read()

    def _pour_time(self) -> PourTimeInput:
        match PourTimeMethod(_given(self.pour_time_method.choice)):
            case PourTimeMethod.SQRT_MASS:
                return SqrtMassPourTime(
                    coefficient_s_per_sqrt_kg=self.coefficient.read(),
                    mass_basis=_given(self.coefficient_basis.choice),
                )
            case PourTimeMethod.CHART:
                points = self.chart_points.rows
                return ChartPourTime(
                    chart=PiecewiseLinearTable.from_points(
                        [_given(row.mass.value) for row in points],
                        [_given(row.pour_time.value) for row in points],
                        x_unit="kg",
                        y_unit=POUR_TIME_UNIT,
                    ),
                    mass_basis=_given(self.chart_basis.choice),
                    source_keys=self.chart_source.keys,
                )
            case PourTimeMethod.MANUAL:
                return ManualPourTime(pour_time_s=_given(self.manual_time.value))

    def _cannot_show(self, content: GatingInputFile) -> str:
        """Why a field cannot hold a value of ``content``, or an empty text."""
        split, count = content.flow_split, len(content.ingates)
        if split is not None and len(split) != count:
            return self.tr(
                "The flow split needs one fraction per ingate. Fractions in the file: {split}, "
                "ingates: {ingates}."
            ).format(split=len(split), ingates=count)
        filters = content.filters
        if filters is not None and filters.count > _MAX_COUNT:
            return self.tr("The number of filters is too large.")
        sourced: list[SourcedValue | LossCoefficientInput | GatingRatioInput | ChartPourTime] = [
            content.density_liquid_kg_per_m3,
            content.density_solid_kg_per_m3,
            content.gravity_m_per_s2,
            content.loss_coefficient,
            content.gating_ratio,
            content.velocity_limit.velocity_limit_m_per_s,
        ]
        if isinstance(content.pour_time, SqrtMassPourTime):
            sourced.append(content.pour_time.coefficient_s_per_sqrt_kg)
        elif isinstance(content.pour_time, ChartPourTime):
            sourced.append(content.pour_time)
        if filters is not None:
            criteria = (filters.capacity_kg_per_m2, filters.filter_to_choke_ratio)
            sourced += [value for value in criteria if value is not None]
        # A line edit cuts a very long text and drops a byte order mark.
        probe = _SourceEntry(self)
        probe.hide()
        try:
            for value in sourced:
                probe.set_keys(value.source_keys)
                if probe.keys != value.source_keys:
                    return self.tr("The source keys of a value are too long, or cannot be shown.")
        finally:
            probe.deleteLater()
        return ""

    def _show_content(self, content: GatingInputFile) -> None:
        """Put ``content`` into the fields and empty every field it has no value for."""
        point = self.decimal_point()
        self._loading = True
        try:
            self.gate_level.set_value(content.gate_level_m, point)
            self.metal_level.set_value(content.metal_level_m, point)
            self.mold_class.set_choice(content.mold_class)
            self.density_liquid.show(content.density_liquid_kg_per_m3, point)
            self.density_solid.show(content.density_solid_kg_per_m3, point)
            self.gravity.show(content.gravity_m_per_s2, point)
            self.gating_mass.set_value(content.gating_mass_kg, point)
            self._show_loss_coefficient(content.loss_coefficient, point)
            self._show_pour_time(content.pour_time, point)
            self._show_ratio(content.gating_ratio, point)
            self._show_velocity_limit(content.velocity_limit, point)
            self.ingates.set_count(len(content.ingates))
            split = content.flow_split or (None,) * len(content.ingates)
            for row, ingate, fraction in zip(
                self.ingates.rows, content.ingates, split, strict=True
            ):
                for axis, coordinate in zip(row.point, ingate.point_m, strict=True):
                    axis.set_value(coordinate, point)
                row.area.set_value(ingate.area_m2, point)
                row.split.set_value(fraction, point)
            self.risers.set_count(len(content.riser_volumes_m3))
            for riser, volume in zip(self.risers.rows, content.riser_volumes_m3, strict=True):
                riser.volume.set_value(volume, point)
            filters = content.filters
            self.filters_check.setChecked(filters is not None)
            self.filter_count.set_value(None if filters is None else filters.count)
            self.filter_capacity.show(
                None if filters is None else filters.capacity_kg_per_m2, point
            )
            self.filter_ratio.show(
                None if filters is None else filters.filter_to_choke_ratio, point
            )
        finally:
            self._loading = False

    def _show_loss_coefficient(self, loss: LossCoefficientInput, point: str) -> None:
        self.loss.show(SourcedValue(loss.value, loss.source_keys), point)
        bounds = loss.valid_range
        self.loss_min.set_value(None if bounds is None else bounds.min, point)
        self.loss_max.set_value(None if bounds is None else bounds.max, point)
        self.head_method.set_choice(loss.effective_head_method)

    def _show_ratio(self, ratio: GatingRatioInput, point: str) -> None:
        for entry, value in zip(self.ratio, ratio.ratio, strict=True):
            entry.set_value(value, point)
        self.ratio_source.set_keys(ratio.source_keys)
        self.system_type.set_choice(ratio.system_type)

    def _show_velocity_limit(self, limit: VelocityLimitInput, point: str) -> None:
        self.velocity_limit.show(limit.velocity_limit_m_per_s, point)
        self.verified.set_choice(_VERIFIED if limit.verified else _NOT_VERIFIED)

    def _show_pour_time(self, pour_time: PourTimeInput, point: str) -> None:
        """Show ``pour_time`` and empty the fields of the other methods."""
        coefficient = chart = manual = None
        match pour_time:
            case SqrtMassPourTime():
                method, coefficient = PourTimeMethod.SQRT_MASS, pour_time
            case ChartPourTime():
                method, chart = PourTimeMethod.CHART, pour_time
            case ManualPourTime():
                method, manual = PourTimeMethod.MANUAL, pour_time.pour_time_s
        self.pour_time_method.set_choice(method)
        self._show_coefficient(coefficient, point)
        self._show_chart(chart, point)
        self.manual_time.set_value(manual, point)

    def _show_coefficient(self, pour_time: SqrtMassPourTime | None, point: str) -> None:
        self.coefficient.show(
            None if pour_time is None else pour_time.coefficient_s_per_sqrt_kg, point
        )
        self.coefficient_basis.set_choice(None if pour_time is None else pour_time.mass_basis)

    def _show_chart(self, chart: ChartPourTime | None, point: str) -> None:
        self.chart_source.set_keys(() if chart is None else chart.source_keys)
        self.chart_basis.set_choice(None if chart is None else chart.mass_basis)
        masses: Sequence[float | None] = (None,) * _MIN_CHART_POINTS
        times: Sequence[float | None] = masses
        if chart is not None:
            masses, times = chart.chart.x, chart.chart.y
        self.chart_points.set_count(len(masses))
        for row, mass, time in zip(self.chart_points.rows, masses, times, strict=True):
            row.mass.set_value(mass, point)
            row.pour_time.set_value(time, point)

    # -- files -------------------------------------------------------------------------

    def _file_filter(self) -> str:
        return self.tr("Gating inputs (*{suffix})").format(suffix=_FILE_SUFFIX)

    def load_dialog(self) -> bool:
        """Let the user choose a file and load it; return whether it was loaded."""
        start = "" if self._path is None else str(self._path)
        chosen, _filter = QFileDialog.getOpenFileName(
            self,
            self.tr("Load gating inputs"),
            start,
            ";;".join((self._file_filter(), self.tr("All files (*)"))),
        )
        return bool(chosen) and self.load_file(Path(chosen))

    def load_file(self, path: Path) -> bool:
        """Show the inputs of the file ``path``; return whether that was done.

        Unsaved changes are offered for saving first. A file with an error leaves the panel as it
        was, and a message says what the reader found.
        """
        # Before the file is read: the user may save the changes to this very file.
        if not self.maybe_save_changes():
            return False
        title = self.tr("Cannot load gating inputs")
        unchanged = self.tr("{name} was not loaded. The inputs in the panel did not change.")
        # Read before the inputs: a change in between leads to a question too many, not to a loss.
        file_bytes = _present_bytes(path)
        try:
            content = read_gating_input_file(path)
        except GatingInputFileError as error:
            _log.warning("cannot load gating inputs: %s", error)
            reason = self._english_text(error.message)
            self._show_error(title, f"{unchanged.format(name=path.name)}\n\n{reason}")
            return False
        reason = self._cannot_show(content)
        if reason:
            self._show_error(title, f"{unchanged.format(name=path.name)}\n\n{reason}")
            return False
        self._show_content(content)
        self._profile_picker.keep_loaded_keys()
        # Without a mold top in the file, levels known from another one can come back with it:
        # loading them is no answer to whether they are right for the present one.
        self._file_mold_top = content.mold_top
        self._file_levels = self._levels
        if content.mold_top is not None:
            self._former_levels[self._levels] = content.mold_top
        self._levels_mold_top = self._former_levels.get(self._levels, self._mold_top)
        self._path = path
        self._file_bytes = file_bytes
        self._changed_outside = False
        self._saved_state = self._state()
        self.retranslate_ui()
        self._set_tab_order()
        self.scroll_area.verticalScrollBar().setValue(0)
        self.inputs_changed.emit()
        return True

    def save_dialog(self) -> bool:
        """Let the user choose a file and save the inputs to it; return whether that was done."""
        if not self._can_save():
            return False
        chosen, _filter = QFileDialog.getSaveFileName(
            self,
            self.tr("Save gating inputs"),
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
        """Save the inputs to ``path``, replacing it; return whether that was done.

        With a missing or wrong value nothing is written, and a message says so. Only the gate
        level may be missing, because the file may leave it out. The user is asked first when the
        file holds changes of another program or comments that would be lost, and may then choose
        another file. The file of the open project and a name that ends in ``.mrcast`` are refused
        with a message, also through a link.
        """
        return self._save(path, ask_if_exists=False)

    def _save(self, path: Path, *, ask_if_exists: bool) -> bool:
        """As :meth:`save_file`; with ``ask_if_exists`` every existing file needs a question."""
        if not self._can_save():
            return False
        content = self._content(path)
        text = _text(content)
        present = _present_bytes(path)
        if self._is_refused(path):
            return False
        while True:
            if self._is_changed_outside(path, present) and not self._changed_outside:
                # Until a save, the inputs in the panel are in no file.
                self._changed_outside = True
                self._refresh()
            losses = self._losses(path, present, text)
            if losses:
                if ask_if_exists:
                    losses.insert(0, self._exists_question(path))
                answer = self._ask_about_losses(losses)
            elif ask_if_exists and not self._may_replace(path):
                answer = _Replace.CANCEL
            else:
                answer = _Replace.YES
            if answer is _Replace.CANCEL:
                return False
            if answer is _Replace.OTHER_FILE:
                return self.save_dialog()
            # The file may have changed while the question was open.
            asked_about, present = present, _present_bytes(path)
            # It may also have become a link, or the file of the project that a job has opened,
            # with the same content.
            if self._is_refused(path):
                return False
            if present == asked_about:
                break
        try:
            write_gating_input_file(content)
        except GatingInputFileError as error:
            _log.warning("cannot save gating inputs: %s", error)
            self._show_not_saved(path, self._english_text(error.message))
            return False
        self._path = path
        self._file_bytes = text.encode("utf-8")
        self._changed_outside = False
        self._file_mold_top = content.mold_top
        self._file_levels = self._levels
        self._saved_state = self._state(in_file=True)
        self._refresh()
        return True

    def _is_refused(self, path: Path) -> bool:
        """Whether a save to ``path`` would, or could, replace a project; if so, say why.

        The writer follows links, so a link to a project counts as the project.
        """
        project = self.project_path()
        error = None if project is None else _project_error(path, project)
        if error is not None:
            _log.warning(
                "cannot save gating inputs: %s may be the file of the open project (%r)",
                path,
                error,
            )
            self._show_not_saved(path, describe_error(error))
            return True
        if _leads_to_project_name(path):
            _log.warning("cannot save gating inputs: %s leads to the name of a project", path)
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
        """Whether every value of the file is there; if not, say so and go to the first one."""
        wrong = self._save_problems()
        if not wrong:
            return True
        self._show_error(
            self.tr("Cannot save gating inputs"),
            self.tr(
                "Values that are missing or wrong: {count}. Each one is named below its field. "
                "The first is: {field}"
            ).format(count=len(wrong), field=wrong[0].name),
        )
        wrong[0].editor.setFocus()
        self._focus_timer.start()
        return False

    def _is_changed_outside(self, path: Path, present: bytes | _Unreadable | None) -> bool:
        """Whether ``path`` is the file of the panel and another program changed its content."""
        return (
            self._path is not None
            and isinstance(present, bytes)
            and present != self._file_bytes
            and _is_same_file(path, self._path)
        )

    def _exists_question(self, path: Path) -> str:
        return self.tr("{name} already exists. Do you want to replace it?").format(name=path.name)

    def _losses(self, path: Path, present: bytes | _Unreadable | None, text: str) -> list[str]:
        """What is lost, for the user, when ``text`` replaces the content ``present`` of ``path``.

        Empty when nothing is: the file is not there, or holds only what the panel read or wrote.
        """
        if present is None:
            return []
        if isinstance(present, _Unreadable):
            return [
                self.tr(
                    "{name} cannot be read, so changes by another program or comments in it may "
                    "be lost. The reason, in English: {reason}"
                ).format(name=path.name, reason=present)
            ]
        # A lone surrogate cannot be written; the writer says so.
        if present == text.encode("utf-8", "surrogatepass"):
            return []
        losses = []
        if self._is_changed_outside(path, present):
            losses.append(
                self.tr(
                    "Another program changed {name} after it was loaded or saved here. Saving "
                    "replaces those changes with the inputs in the panel."
                ).format(name=path.name)
            )
        if _toml_comments(present.decode("utf-8", "replace")) - _toml_comments(text):
            losses.append(
                self.tr(
                    "{name} has comments. Saving removes them, because the panel writes only the "
                    "inputs."
                ).format(name=path.name)
            )
        return losses

    def _ask_about_losses(self, losses: Sequence[str]) -> _Replace:
        """Ask whether to replace the file although ``losses`` are lost; Cancel is the default."""
        consequence = self.tr("Cancel writes nothing and keeps the inputs in the panel.")
        box = self._message_box(self.tr("Replace file"), "\n\n".join((*losses, consequence)))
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
            return _Replace.YES
        return _Replace.OTHER_FILE if clicked is other_button else _Replace.CANCEL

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

        Inputs with a missing or wrong value cannot be saved: then the question says so and offers
        only to discard them. ``False`` when the user cancels, or wants to save but the inputs were
        not saved.
        """
        if not self.is_modified:
            return True
        buttons = QMessageBox.StandardButton
        lost = ""
        if self._only_left_out_is_unsaved:
            lost = " ".join((self._left_out_text(), self.tr("Discard them?")))
        elif wrong := self._save_problems():
            lost = " ".join(
                (
                    self.tr(
                        "The gating inputs have unsaved changes. They cannot be saved as they are."
                    ),
                    self._wrong_count_text(len(wrong)),
                    self.tr("Discard the changes?"),
                )
            )
        if lost:
            answer = QMessageBox.question(
                self,
                self.tr("Unsaved changes"),
                lost,
                buttons.Discard | buttons.Cancel,
                buttons.Cancel,
            )
            return answer == buttons.Discard
        answer = QMessageBox.question(
            self,
            self.tr("Unsaved changes"),
            self.tr("The gating inputs have unsaved changes. Save them?"),
            buttons.Save | buttons.Discard | buttons.Cancel,
            buttons.Save,
        )
        if answer == buttons.Save:
            return self.save_dialog()
        return answer == buttons.Discard

    def _english_text(self, message: str) -> str:
        """``message`` of the reader or the writer, which is not translated, with a word on that."""
        return self.tr("The reason, in English: {message}").format(message=message)

    def _show_not_saved(self, path: Path, reason: str) -> None:
        problem = self.tr("{name} was not saved.").format(name=path.name)
        self._show_error(self.tr("Cannot save gating inputs"), f"{problem}\n\n{reason}")

    def _show_error(self, title: str, text: str) -> None:
        self._message_box(title, text).exec()

    def _message_box(self, title: str, text: str) -> QMessageBox:
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Warning)
        # A file name or a source key may contain "<": never read it as rich text.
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
            self, "_font_timer"
        ):
            self._font_timer.start()

    def retranslate_ui(self) -> None:
        """Set every user-visible string in the current language."""
        self.setWindowTitle(self.tr("Gating inputs"))
        self.stored_label.setText(
            self.tr(
                "Not stored in the project: save the inputs to a file of their own. A value "
                "without a source key is accepted, but the calculation warns about it."
            )
        )
        self.load_button.setText(self.tr("Load from a file..."))
        self.save_button.setText(self.tr("Save to a file..."))
        self.calculate_button.setText(self.tr("Calculate"))
        self._retranslate_sections()
        self._retranslate_choices()
        self._retranslate_rows()
        # The separator follows the language; the inputs do not change with it.
        point = self.decimal_point()
        self._loading = True
        try:
            for entry in (*self._fixed_entries(), *self._row_entries()):
                if isinstance(entry, _NumberEntry):
                    entry.show_decimal_point(point)
        finally:
            self._loading = False
        self._refresh()

    def _retranslate_sections(self) -> None:
        self.levels_heading.setText(self.tr("Levels and mold"))
        self.confirm_levels_button.setText(self.tr("The levels are right"))
        self.gate_level.set_label(self.tr("Reference gate level (mm)"))
        self.metal_level.set_label(self.tr("Metal level in the pouring basin (mm)"))
        self.mold_class.set_label(self.tr("Mold"))

        self.metal_heading.setText(self.tr("Metal and gravity"))
        self._label_sourced(self.density_liquid, self.tr("Density of the liquid metal (kg/m³)"))
        self._label_sourced(self.density_solid, self.tr("Density of the solid metal (kg/m³)"))
        self._label_sourced(self.gravity, self.tr("Gravitational acceleration (m/s²)"))
        self.gating_mass.set_label(self.tr("Mass of the gating system (kg)"))

        self.profile_heading.setText(self.tr("Foundry profile"))

        self.loss_heading.setText(self.tr("Loss coefficient"))
        self._label_sourced(self.loss, self.tr("Loss coefficient μ"))
        self.loss_min.set_label(self.tr("Validity range of μ, from (optional)"))
        self.loss_max.set_label(self.tr("Validity range of μ, to (optional)"))
        self.head_method.set_label(self.tr("Effective head that μ was determined with"))

        self.pour_time_heading.setText(self.tr("Pour time"))
        self.pour_time_method.set_label(self.tr("Method"))
        self.pour_time_note.setText(self.tr("Only the values of the chosen method are saved."))
        self._label_sourced(self.coefficient, self.tr("Pour time coefficient (s/√kg)"))
        self.coefficient_basis.set_label(self.tr("Mass the coefficient is stated for"))
        self.chart_points.add_button.setText(self.tr("Add a chart point"))
        self.chart_source.set_label(self._source_label(), of=self.tr("Pour time chart"))
        self.chart_basis.set_label(self.tr("Mass the chart is stated for"))
        self.manual_time.set_label(self.tr("Pour time (s)"))

        self.ratio_heading.setText(self.tr("Gating ratio"))
        for entry, text in zip(
            self.ratio,
            (
                self.tr("Sprue bottom (relative area)"),
                self.tr("Runner (relative area)"),
                self.tr("All ingates in total (relative area)"),
            ),
            strict=True,
        ):
            entry.set_label(text)
        self.ratio_source.set_label(self._source_label(), of=self.ratio_heading.text())
        self.system_type.set_label(self.tr("System type"))

        self.velocity_heading.setText(self.tr("Ingate velocity"))
        self._label_sourced(self.velocity_limit, self.tr("Ingate velocity limit (m/s)"))
        self.verified.set_label(self.tr("Source of the limit for this alloy family"))

        self.ingates_heading.setText(self.tr("Ingates"))
        self.ingates_note.setText(
            self.tr(
                "The point where the ingate meets the casting, in model coordinates. Give the "
                "areas for every ingate, or for none to take them from the gating ratio. Give the "
                "fractions of the flow for every ingate, or for none to split it by the areas."
            )
        )
        self.place_button.setText(self.tr("Place in the 3D view"))
        self.place_note.setText(
            self.tr(
                "Click on the casting to place an ingate. Drag its marker to move it, or click the "
                "marker and press Delete to remove the ingate. Esc ends the placing."
            )
        )
        self._describe_place_button()
        self.ingates.add_button.setText(self.tr("Add an ingate"))
        self.risers_heading.setText(self.tr("Risers"))
        self.risers.add_button.setText(self.tr("Add a riser"))

        self.filters_heading.setText(self.tr("Filters"))
        self.filters_check.setText(self.tr("The gating system has a filter"))
        self.filters_note.setText(
            self.tr("The values of the filter are saved only while this is checked.")
        )
        self.filters_check.setAccessibleDescription(self.filters_note.text())
        self.filter_count.set_label(self.tr("Number of filters"))
        self._label_sourced(
            self.filter_capacity, self.tr("Filter capacity (kg/m², one criterion is enough)")
        )
        self._label_sourced(
            self.filter_ratio,
            self.tr("Ratio of the filter area to the choke area (one criterion is enough)"),
        )

    def _source_label(self) -> str:
        return self.tr("Source keys, separated by commas")

    def _label_sourced(self, entries: _SourcedEntries, text: str) -> None:
        entries.number.set_label(text)
        entries.source.set_label(self._source_label(), of=text)

    def _retranslate_choices(self) -> None:
        basis = {"casting": self.tr("casting mass"), "gross_poured": self.tr("gross poured mass")}
        # What stands for no choice, and the text of every choice.
        none = self.tr("(not chosen)")
        texts: tuple[tuple[_ChoiceEntry, str, dict[str, str]], ...] = (
            (
                self.mold_class,
                none,
                {"sand": self.tr("sand mold"), "permanent": self.tr("permanent mold")},
            ),
            (
                self.head_method,
                self.tr("not stated"),
                {
                    "fill_profile": self.tr("from the real shape"),
                    "two_heights": self.tr("from two heights"),
                    "other": self.tr("by another method"),
                },
            ),
            (
                self.pour_time_method,
                none,
                {
                    PourTimeMethod.SQRT_MASS: self.tr("from the square root of the mass"),
                    PourTimeMethod.CHART: self.tr("from the chart of the foundry"),
                    PourTimeMethod.MANUAL: self.tr("entered by the engineer"),
                },
            ),
            (self.coefficient_basis, none, basis),
            (self.chart_basis, none, basis),
            (
                self.system_type,
                none,
                {
                    "unpressurized": self.tr("unpressurized"),
                    "pressurized": self.tr("pressurized"),
                    "naturally_pressurized": self.tr("naturally pressurized"),
                },
            ),
            (
                self.verified,
                none,
                {_VERIFIED: self.tr("verified"), _NOT_VERIFIED: self.tr("not verified")},
            ),
        )
        for entry, none_text, names in texts:
            entry.set_texts(none_text, names.__getitem__)

    def _retranslate_rows(self) -> None:
        """Number the rows of the lists and set their texts."""
        remove = self.tr("Remove")
        headings: tuple[tuple[Sequence[_Row], str], ...] = (
            (self.chart_points.rows, self.tr("Point {number}")),
            (self.ingates.rows, self.tr("Ingate {number}")),
            (self.risers.rows, self.tr("Riser {number}")),
        )
        for rows, heading in headings:
            for number, row in enumerate(rows, start=1):
                text = heading.format(number=number)
                row.heading.setText(text)
                row.remove_button.setText(remove)
                row.remove_button.setAccessibleName(f"{remove}: {text}")
        for point in self.chart_points.rows:
            point.mass.set_label(self.tr("Mass (kg)"), of=point.heading.text())
            point.pour_time.set_label(self.tr("Pour time (s)"), of=point.heading.text())
        for ingate in self.ingates.rows:
            axes = (self.tr("X (mm)"), self.tr("Y (mm)"), self.tr("Z (mm)"))
            name = ingate.heading.text()
            for entry, text in zip(ingate.point, axes, strict=True):
                entry.set_label(text, of=name)
            ingate.area.set_label(self.tr("Area (cm², optional)"), of=name)
            ingate.split.set_label(self.tr("Fraction of the flow, 0 to 1 (optional)"), of=name)
        for riser in self.risers.rows:
            riser.volume.set_label(self.tr("Volume (cm³)"), of=riser.heading.text())

    def levels_note_text(self) -> str:
        """Return what the levels are measured along, and where the casting lies along it."""
        if self._mold_top is None:
            return self.tr(
                "Both levels are heights along the mold top, from the origin of the model. The "
                "mold top is not chosen yet."
            )
        text = self.tr(
            "Both levels are heights along the mold top, {direction}, from the origin of the model."
        ).format(direction=self._direction_text(self._mold_top))
        if self._casting_range_m is None:
            return text
        low, high = (
            localize_number(parting_height_text(height_m), self.decimal_point())
            for height_m in self._casting_range_m
        )
        casting = self.tr("The bottom of the casting is at {low} mm, its top at {high} mm.").format(
            low=low, high=high
        )
        return f"{text} {casting}"

    def levels_check_text(self) -> str:
        """Return that the levels were entered for another mold top, or an empty text."""
        if not self.levels_need_check:
            return ""
        assert self._levels_mold_top is not None  # levels_need_check
        assert self._mold_top is not None
        return self.tr(
            "The mold top was {before} when the levels were entered, and is {now} now. The same "
            "numbers mean other heights in the casting. Correct the levels, or confirm that they "
            "are right."
        ).format(
            before=self._direction_text(self._levels_mold_top),
            now=self._direction_text(self._mold_top),
        )

    def _direction_text(self, mold_top: MoldOrientation) -> str:
        return mold_top_label(mold_top, self.decimal_point())

    def gate_level_note_text(self) -> str:
        """Return which level the calculation takes for the empty field."""
        level_m = self._offered_gate_level_m
        if level_m is None:
            return ""
        shown = format_significant(display_zero(m_to_mm(level_m)), _SHOWN_DIGITS)
        return self.tr(
            "Empty: the calculation takes the height of the parting plane of the project, "
            "{level} mm. The file is saved without a gate level."
        ).format(level=localize_number(shown, self.decimal_point()))

    def file_text(self) -> str:
        """Return the file of the inputs and whether something is not saved."""
        if self._path is None:
            name = self.tr("File: none yet")
        else:
            name = self.tr("File: {name}").format(name=self._path.name)
        if not self.is_modified:
            return name
        left_out = self._only_left_out_is_unsaved
        unsaved = self._left_out_text() if left_out else self.tr("Unsaved changes")
        return f"{name}\n{unsaved}"

    def _left_out_text(self) -> str:
        return self.tr(
            "Not in the file: values of a pour time method that is not chosen, or of a filter "
            "that is switched off."
        )

    def status_text(self) -> str:
        """Return how many values are missing or wrong, or that the levels need a check."""
        count = len(self._problems())
        if not count and self.levels_need_check:
            return self.tr("No value is missing, but the levels have to be checked.")
        if not count:
            return self.tr("No value is missing or wrong.")
        return self._wrong_count_text(count)

    def _wrong_count_text(self, count: int) -> str:
        return self.tr(
            "Values that are missing or wrong: {count}. Each one is named below its field."
        ).format(count=count)
