"""Finds the lines of a text that govern other lines: headings, lead-ins and list parents.

``### Neck`` over a list says that the heights in it belong to the neck, and ``Required values:``
changes what a number below it means. :meth:`TextLayout.governors` returns these lines for a
place in the text:

* the last heading before it, and the headings of a higher level above that one. A short line
  without a point at its end, on its own or over a list, counts as a heading of the lowest level;
* the last line that ends with a colon, down to the end of the paragraph or the list after it;
* the list items above it with a smaller indent.
"""

import re
from bisect import bisect_right
from dataclasses import dataclass
from typing import Final

__all__ = ["TextLayout"]

_HEADING_RE: Final = re.compile(r" {0,3}(#{1,6}) ")
_ITEM_RE: Final = re.compile(r"\s*(?:[-+\u2022\u2013]|\d+[.)]) ")
_TITLE_LEVEL: Final = 7
"""The level of a heading without ``#``, below all others."""
_TITLE_WORDS: Final = 8
"""A longer line without a point is a sentence, not a heading."""
_VALUE_RE: Final = re.compile(r"[|=]|: ")
"""What a heading does not have: a table cell, or a value as in ``Height: 5 cm``."""
_NO_TITLE_END: Final = (".", ",", ";", ":", "!", "?")

Span = tuple[int, int]


@dataclass(frozen=True, slots=True)
class _Line:
    start: int
    end: int
    indent: int
    is_item: bool
    level: int
    """The level of a heading, else 0."""
    is_lead_in: bool


class TextLayout:
    """The headings and lists of one plain text."""

    def __init__(self, text: str) -> None:
        self._starts: list[int] = []
        self._governors: list[tuple[Span, ...]] = []
        lines = text.split("\n")
        headings: list[_Line] = []
        parents: list[_Line] = []
        lead_in: _Line | None = None
        is_lead_in_used = False
        is_after_blank = True
        start = 0
        for index, content in enumerate(lines):
            following = lines[index + 1] if index + 1 < len(lines) else ""
            line = _read_line(content, start, is_after_blank, following)
            start += len(content) + 1
            self._starts.append(line.start)
            if not content.strip():
                is_after_blank = True
                self._governors.append(())
                continue
            if line.level:
                headings = [h for h in headings if h.level < line.level]
                parents, lead_in = [], None
            elif is_after_blank and not line.is_item and not line.indent:
                parents, lead_in = [], None if is_lead_in_used else lead_in
            parents = [p for p in parents if p.indent < line.indent]
            if line.is_lead_in and not line.indent and not line.is_item:
                lead_in = None
            found = [*headings, *([] if lead_in is None else [lead_in]), *parents]
            self._governors.append(tuple((g.start, g.end) for g in found))
            if line.level:
                headings.append(line)
            elif line.is_lead_in and not line.indent and not line.is_item:
                lead_in, is_lead_in_used = line, False
            else:
                parents.append(line)
                is_lead_in_used = True
            is_after_blank = False

    def governors(self, place: int) -> tuple[Span, ...]:
        """Return the lines that govern the line at ``place``, the nearest one last."""
        return self._governors[bisect_right(self._starts, place) - 1]


def _read_line(content: str, start: int, is_after_blank: bool, following: str) -> _Line:
    end = start + len(content)
    shown = content.strip()
    indent = len(content) - len(content.lstrip())
    is_item = _ITEM_RE.match(content) is not None
    level = 0
    if heading := _HEADING_RE.match(content):
        level = len(heading[1])
    elif (
        shown
        and is_after_blank
        and not indent
        and not is_item
        and not _VALUE_RE.search(shown)
        and not shown.endswith(_NO_TITLE_END)
        and len(shown.split()) <= _TITLE_WORDS
        and (not following.strip() or _ITEM_RE.match(following) or "|" in following)
    ):
        level = _TITLE_LEVEL
    is_lead_in = not level and shown.endswith(":")
    return _Line(start, end, indent, is_item, level, is_lead_in)
