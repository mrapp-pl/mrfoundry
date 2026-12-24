"""Finds the tables of a text: lines with ``|`` between the cells."""

import re
from bisect import bisect_right
from collections.abc import Sequence
from dataclasses import dataclass
from itertools import pairwise
from typing import Final

__all__ = ["TextTables"]

_BAR_RE: Final = re.compile(r"\|")
_RULE_RE: Final = re.compile(r"[ |:-]+")
"""The line under the header: ``|---|:-:|``."""

Span = tuple[int, int]


@dataclass(frozen=True, slots=True)
class _Row:
    start: int
    cells: tuple[Span, ...]
    header: "_Row | None"
    before: "_Row | None"
    """The row above it in the same table."""


class TextTables:
    """The cells of all tables of one text. The outer bars of a row can be missing."""

    def __init__(self, text: str) -> None:
        self._rows: list[_Row] = []
        header: _Row | None = None
        before: _Row | None = None
        start = 0
        for line in text.split("\n"):
            end = start + len(line)
            if "|" not in line:
                header = before = None
            elif not _RULE_RE.fullmatch(line):
                row = _Row(start, _cells(line, start), header, before)
                self._rows.append(row)
                header, before = header or row, row
            start = end + 1
        self._starts = [row.start for row in self._rows]

    def row(self, place: int) -> tuple[tuple[Span, Span], ...]:
        """Return the cells of the row at ``place``, each with the header of its column."""
        index = bisect_right(self._starts, place) - 1
        if index < 0 or self._rows[index].header is None:
            return ()
        header = self._rows[index].header
        assert header is not None
        return tuple(zip(self._rows[index].cells, header.cells, strict=False))

    def titles(self, places: Sequence[int]) -> dict[int, tuple[Span, ...]]:
        """Return the cells that also describe the cell at each of ``places``, the places of values.

        These are the other cells of its row without a value, and the last row above it without
        any value: a second header or a title inside the table.
        """
        rows: dict[int, list[int]] = {}
        for place in places:
            index = bisect_right(self._starts, place) - 1
            if index >= 0 and place < self._rows[index].cells[-1][1]:
                rows.setdefault(self._rows[index].start, []).append(place)
        title_of: dict[int, _Row | None] = {}
        for row in self._rows:
            above = row.before
            if above is None or above is row.header:
                title_of[row.start] = None
            else:
                title_of[row.start] = title_of[above.start] if above.start in rows else above
        found = {}
        for row in self._rows:
            values = rows.get(row.start, [])
            others = [
                cell for cell in row.cells[1:] if not any(cell[0] <= p < cell[1] for p in values)
            ]
            title = title_of[row.start]
            for place in values:
                spans = [*others, *(() if title is None else title.cells)]
                if title is not None and len(title.cells) == len(row.cells):
                    column = next(k for k, (_, end) in enumerate(row.cells) if place < end)
                    spans = [*others, title.cells[0], title.cells[column]]
                found[place] = tuple(spans)
        return found

    def cells(self, place: int) -> tuple[Span, Span | None, Span | None] | None:
        """Return the cell at ``place``, the header of its column and the first cell of its row.

        The header is ``None`` in the header itself, the first cell is ``None`` for itself.
        ``None`` is returned for a place outside all tables.
        """
        index = bisect_right(self._starts, place) - 1
        if index < 0:
            return None
        row = self._rows[index]
        for column, (start, end) in enumerate(row.cells):
            if start <= place < end:
                header = None
                if row.header is not None and column < len(row.header.cells):
                    header = row.header.cells[column]
                return (start, end), header, row.cells[0] if column else None
        return None


def _cells(line: str, start: int) -> tuple[Span, ...]:
    bars = [match.start() for match in _BAR_RE.finditer(line)]
    edges = [-1, *bars, len(line)]
    spans = [(start + a + 1, start + b) for a, b in pairwise(edges)]
    if not line[: bars[0]].strip():
        spans = spans[1:]
    if not line[bars[-1] :].strip("| "):
        spans = spans[:-1]
    return tuple(spans)
