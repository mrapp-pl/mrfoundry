"""Numbers in the desktop app with the decimal separator of the UI language.

The figures are formatted once, in Python, the way the ``mrf`` command prints them (a dot
as the decimal separator, see :mod:`mrfoundry.app.wall_text` and
:mod:`mrfoundry.app.modulus_text`); the desktop app passes every finished number text
through :func:`localize_number` with the decimal separator of its UI language, so Polish
shows ``12,5`` where English and the CLI show ``12.5``. Only the separator changes: the
digits, the rounding and the sign stay as formatted, and no digit grouping is added.

This module does not import Qt and keeps no state: the caller passes the separator (the
main window takes it from :func:`mrfoundry.app.languages.language_decimal_point` of the
active language), and the default is the dot, so code that does not pass one is unaffected.
"""

from __future__ import annotations

from typing import Final

__all__ = ["C_DECIMAL_POINT", "localize_number"]

C_DECIMAL_POINT: Final = "."
"""The decimal separator of the C locale, used by the CLI and by default."""


def localize_number(text: str, decimal_point: str = C_DECIMAL_POINT) -> str:
    """Return the number ``text`` (formatted with a dot) with ``decimal_point`` instead.

    ``text`` is a number only, such as ``"12.5"``, ``"+20.5"`` or ``"1.2e-05"``, never a
    sentence: a period that ends a sentence must stay a period.
    """
    if decimal_point == C_DECIMAL_POINT:
        return text
    return text.replace(C_DECIMAL_POINT, decimal_point)
