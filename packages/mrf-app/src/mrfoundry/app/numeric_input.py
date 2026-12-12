"""Number entry that accepts both ``.`` and ``,`` as the decimal separator.

A Qt spin box reads its text with the locale of the UI language, so with the English
locale the typed ``1,5`` is read as the group-separated number 15, and with the Polish
locale ``12.5`` becomes 125 or 12: a different number, silently. :class:`DecimalSpinBox`
keeps showing the number in the UI locale but reads what is typed with
:func:`parse_decimal`: either separator is a decimal separator, neither is ever a group
separator, and text that could mean more than one number is rejected instead of guessed.
"""

from __future__ import annotations

import math
import re
from typing import Final

from PySide6.QtGui import QValidator
from PySide6.QtWidgets import QDoubleSpinBox, QWidget

__all__ = ["DecimalSpinBox", "parse_decimal"]

_MINUS_SIGN: Final = "\u2212"
"""U+2212 MINUS SIGN: typed or pasted for a minus, it is read as ``-`` (never dropped)."""
_FULL: Final = re.compile(r"[+-]?(?:[0-9]+(?:[.,][0-9]*)?|[.,][0-9]+)")
"""A sign, ASCII digits and at most one separator (``.`` or ``,``); no exponent, no grouping."""
_PARTIAL: Final = re.compile(r"[+-]?[.,]?")
"""What can still become a number while the user types: ``""``, ``-``, ``,``, ``-.``."""


def parse_decimal(text: str) -> float | None:
    """Return the number ``text`` states, or ``None`` if it is not a plain decimal number.

    Both ``.`` and ``,`` are the decimal separator, so ``"12.5"``, ``"12,5"`` and
    ``"1,234"`` (1.234, not 1234) read as written. Group separators, an exponent, spaces
    inside the number, a second separator (``1.234,5``, ``1,2,3``) and non-finite words
    are rejected: ``None``, never a guess. Surrounding whitespace is ignored. Only the ASCII
    digits 0-9 count (not Arabic-Indic or fullwidth ones), and U+2212 is a minus sign.
    """
    candidate = text.strip().replace(_MINUS_SIGN, "-")
    if _FULL.fullmatch(candidate) is None:
        return None
    value = float(candidate.replace(",", "."))
    return value if math.isfinite(value) else None


class DecimalSpinBox(QDoubleSpinBox):
    """A :class:`QDoubleSpinBox` that reads typed numbers with :func:`parse_decimal`.

    The number is still shown with the decimal separator of the box's locale. Input that
    :func:`parse_decimal` rejects is not accepted: the box keeps its previous value when
    the user confirms it. Typed ``1,234`` is 1.234 (a spin box in millimeters has no use
    for a thousands separator), but a box showing 2 decimals refuses it, like any number with
    more digits after the separator than the box shows: it is never rounded silently.

    While typing, a whitespace character anywhere in the number (the Polish thousands
    separator is a space) is refused, so the key is ignored and the digits that follow are
    still accepted: ``1 234,5`` typed key by key reads 1234.5, the number meant, and a space
    is never a decimal separator, so this reading is unambiguous. (A pasted text with a space
    in it is refused as a whole.)

    A letter of any script is different: it is kept in the field and the text is flagged as not
    yet a number (``Intermediate``), so ``2e1`` stays visible as typed and is never read as 21
    or as exponent notation. The same holds for ``1ę5`` (AltGr+E on the Polish keyboard),
    ``1é5`` or a Cyrillic letter that looks like ``e`` (U+0435): never read as 15 or 21.
    Confirming it does not change the value. Non-ASCII digits are not letters and stay refused.
    """

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setKeyboardTracking(False)

    def _bare(self, text: str) -> str:
        """The number part of ``text``, without the box's exact prefix and suffix.

        The suffix is removed as it is set (``" mm"`` with its space), not stripped: a space
        typed after the number stays in the result, where :meth:`_state` refuses it.
        """
        prefix, suffix = self.prefix(), self.suffix()
        if prefix and text.startswith(prefix):
            text = text[len(prefix) :]
        if suffix and text.endswith(suffix):
            text = text[: len(text) - len(suffix)]
        return text

    def validate(self, input: str, pos: int) -> tuple[QValidator.State, str, int]:
        """Qt validation of the text being typed (``QValidator.State`` and the arguments)."""
        state = self._state(self._bare(input))
        return (state, input, pos)

    def _too_precise(self, text: str) -> bool:
        """Whether ``text`` has more digits after the separator than the box shows."""
        separator = max(text.rfind("."), text.rfind(","))
        return separator >= 0 and len(text) - separator - 1 > self.decimals()

    def _state(self, bare: str) -> QValidator.State:
        if any(character.isspace() for character in bare):
            return QValidator.State.Invalid
        if any(character.isalpha() for character in bare):
            # A letter of any script is kept in the field, never dropped: dropping the key
            # would make "1e1" (or "1ę1", "1é1") read as 11.
            # Not a number, so it is not committed (the box falls back to its previous value).
            return QValidator.State.Intermediate
        text = bare.replace(_MINUS_SIGN, "-")
        if _PARTIAL.fullmatch(text) is not None:
            return QValidator.State.Intermediate
        value = parse_decimal(text)
        if value is None:
            return QValidator.State.Invalid
        if self._too_precise(text):
            return QValidator.State.Invalid
        if not self.minimum() <= value <= self.maximum():
            return QValidator.State.Intermediate
        return QValidator.State.Acceptable

    def valueFromText(self, text: str) -> float:
        """The typed number, or the current value if the text is not a plain number."""
        value = parse_decimal(self._bare(text))
        return self.value() if value is None else value

    def fixup(self, input: str) -> str:
        """Keep the text as typed: Qt's own fixup would strip a group separator (``1,2,3``)."""
        return input
