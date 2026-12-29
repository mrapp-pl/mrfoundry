"""One line of the command line for all values that were given without a source (issue #3044).

A rule gives one ``missing_source`` warning for each value, with the name of the value in the code.
The commands print one line instead, with the names of their own output and the option or the field
that takes the source. Results, files and the app window keep one warning per value.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from typing import Protocol

from mrfoundry.core.validity import WarningCode

__all__ = ["warning_texts_with_one_source_line"]


class _Warning(Protocol):
    """A warning of a rule, of an import or of a stored result; only some have a ``quantity``."""

    @property
    def code(self) -> str: ...

    @property
    def message(self) -> str: ...


def warning_texts_with_one_source_line(
    warnings: Iterable[_Warning],
    names: Mapping[str, tuple[str, str]],
    *,
    remedy: str,
) -> list[tuple[str, str]]:
    """The code and the text of every line to print for ``warnings``, in their order.

    ``names`` has, for the quantity of a value, its name in the output and the option or field for
    its source. The line about these values stands where the first of their warnings was, and
    ``remedy`` says how to give a source. A missing source of any other quantity keeps its text.
    """
    lines: list[tuple[str, str]] = []
    missing: dict[str, None] = {}  # each value once, in the order of the warnings
    place = 0
    for warning in warnings:
        quantity = str(getattr(warning, "quantity", None))
        if warning.code == WarningCode.MISSING_SOURCE and quantity in names:
            if not missing:
                place = len(lines)
            missing[quantity] = None
        else:
            lines.append((str(warning.code), warning.message))
    if missing:
        text = _source_text([names[quantity] for quantity in missing], remedy)
        lines.insert(place, (WarningCode.MISSING_SOURCE.value, text))
    return lines


def _source_text(values: Sequence[tuple[str, str]], remedy: str) -> str:
    given = "this value was" if len(values) == 1 else f"these {len(values)} values were"
    listed = ", ".join(f"{name} ({place})" for name, place in values)
    return f"{given} given without a source, so the result has low confidence: {listed}; {remedy}"
