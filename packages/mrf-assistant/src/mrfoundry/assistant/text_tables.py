"""Finds the tables of a text: lines with ``|`` between the cells."""

import re
from bisect import bisect_right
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


class TextTables:
    """The cells of all tables of one text. The outer bars of a row can be missing."""

    def __init__(self, text: str) -> None:
        self._rows: list[_Row] = []
        header: _Row | None = None
        start = 0
        for line in text.split("\n"):
            end = start + len(line)
            if "|" not in line:
                header = None
            elif not _RULE_RE.fullmatch(line):
                row = _Row(start, _cells(line, start), header)
                self._rows.append(row)
                header = header or row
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
