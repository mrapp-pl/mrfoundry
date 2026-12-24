"""What a text says about its numbers: which quantity and which part of the casting.

This is a set of word patterns, not an understanding of the text. It answers three questions
about a number, each from the words of its sentence or its table cell:

* the kind of quantity (:meth:`TextContext.quantity`): "the **modulus** is 12 mm",
* the parts named with it (:meth:`TextContext.objects`): "the modulus of the **riser**",
* the numbers of those parts (:meth:`TextContext.labels`): "the modulus of **zone 2**".
"""

import re
from collections.abc import Sequence
from dataclasses import dataclass
from enum import IntEnum
from functools import cached_property
from typing import Final

from mrfoundry.assistant.lexicon import LEXICONS, OBJECT_WORDS, QUANTITY_WORDS
from mrfoundry.assistant.lexicon_types import GENERIC_KINDS, KINDS
from mrfoundry.assistant.text_numbers import NumberKind, TextNumber, is_joined
from mrfoundry.assistant.text_units import unit_exponents

__all__ = ["Binding", "NamedQuantity", "TextContext"]


class Binding(IntEnum):
    """How closely the words that name a quantity stand to the number."""

    NONE = 0
    AFTER = 1
    """Only later in the sentence."""
    BEFORE = 2
    """Earlier in the sentence, with other words between."""
    TIGHT = 3
    """Joined to the number: "a modulus of 12 mm", "12 mm thick"."""


@dataclass(frozen=True, slots=True)
class NamedQuantity:
    """The kinds of quantity the text can mean for a number, and how sure that is."""

    kinds: frozenset[str] = frozenset()
    binding: Binding = Binding.NONE
    start: int = -1
    end: int = -1


@dataclass(frozen=True, slots=True)
class _Term:
    start: int
    end: int
    name: str


def _joined(field: str) -> str:
    return "|".join(getattr(lexicon, field) for lexicon in LEXICONS.values())


_SENTENCE_END_RE: Final = re.compile(r"\n|[;!?.](?= |\n|$)")
_ABBREVIATION_RE: Final = re.compile(
    r"(?<!\w)(?:approx|ok|np|nr|no|tys|sek|godz|proc|st|kw|sześc|dia|deg|e\.g|i\.e|vs|ca)$",
    re.IGNORECASE,
)
_OBJECT: Final = "|".join(word.pattern.pattern for word in OBJECT_WORDS)
_FILL: Final = r"[ ():=≈~,']"
_TIGHT_GAP_RE: Final = re.compile(
    rf"(?:{_FILL}|(?<!\w)(?:{_joined('copula')}|{_joined('of_words')}|{_joined('label_signs')}|"
    rf"s|\d{{1,3}})(?!\w)|{_OBJECT})*",
    re.IGNORECASE,
)
_AFTER_GAP_RE: Final = re.compile(
    rf"[ -](?:(?:is|are|jest|to|in|of|w|the|a) )*(?:(?:{_OBJECT}) )?", re.IGNORECASE
)
_AND_GAP_RE: Final = re.compile(
    r" ?(?:,|/|&)? ?(?:(?:and|or|i|oraz|lub) )?(?:the |its )?", re.IGNORECASE
)
_OF_GAP_RE: Final = re.compile(rf"(?: |(?<!\w)(?:{_joined('of_words')})(?!\w))*", re.IGNORECASE)
_LINK_GAP_RE: Final = re.compile(
    rf"(?:[ (]|(?<!\w)(?:{_joined('link_words')}|{_joined('label_signs')})(?!\w)|{_OBJECT})*",
    re.IGNORECASE,
)
_QUALIFIERS: Final = {
    name: re.compile(
        "|".join(rf"(?<!\w)(?:{lexicon.qualifiers[name]})(?!\w)" for lexicon in LEXICONS.values()),
        re.IGNORECASE,
    )
    for name in LEXICONS["en"].qualifiers
}
_LIMIT: Final = "limit"
_LIMIT_GAP_RE: Final = re.compile(
    rf"(?:[ =≈~(]|(?<!\w)(?:{_joined('copula')})(?!\w))*", re.IGNORECASE
)
_TABLE_ROW_RE: Final = re.compile(r"^ *\|.*\| *$")


def _find_terms(text: str) -> tuple[_Term, ...]:
    """Find the words for quantities. Of two that overlap, the longer one counts."""
    found = [
        _Term(*match.span(), word.kind)
        for word in QUANTITY_WORDS
        for match in word.pattern.finditer(text)
    ]
    found.sort(key=lambda term: (term.start - term.end, term.start))
    chosen: list[_Term] = []
    for term in found:
        if all(term.end <= other.start or term.start >= other.end for other in chosen):
            chosen.append(term)
    return tuple(sorted(chosen, key=lambda term: term.start))


class TextContext:
    """Looks up the words around the numbers of one text."""

    def __init__(self, text: str, numbers: Sequence[TextNumber]) -> None:
        self.text = text
        self.numbers = tuple(numbers)
        self._labels = tuple(n for n in numbers if n.kind is NumberKind.LABEL)

    @cached_property
    def _terms(self) -> tuple[_Term, ...]:
        inside = [(number.start, number.end) for number in self.numbers]
        return tuple(
            term
            for term in _find_terms(self.text)
            if not any(start < term.end and term.start < end for start, end in inside)
        )

    @cached_property
    def _object_terms(self) -> tuple[_Term, ...]:
        found = [
            _Term(*match.span(), word.name)
            for word in OBJECT_WORDS
            for match in word.pattern.finditer(self.text)
        ]
        return tuple(sorted(found, key=lambda term: term.start))

    @cached_property
    def _sentences(self) -> tuple[tuple[int, int], ...]:
        spans, start = [], 0
        for match in _SENTENCE_END_RE.finditer(self.text):
            if match[0] == "." and self._is_inside(match.start(), start):
                continue
            spans.append((start, match.end()))
            start = match.end()
        spans.append((start, len(self.text)))
        return tuple(spans)

    def _is_inside(self, point: int, start: int) -> bool:
        """Whether a point ends an abbreviation or an ordinal (``2. strefa``), no sentence."""
        if _ABBREVIATION_RE.search(self.text, start, point):
            return True
        following = self.text[point + 1 :].lstrip(" ")[:1]
        return self.text[point - 1 : point].isdigit() and following.islower()

    def sentence(self, place: int) -> tuple[int, int]:
        """Return the sentence, the line or the table cell around ``place``."""
        for start, end in self._sentences:
            if start <= place < end:
                line_start, line_end = self._line(place)
                if not _TABLE_ROW_RE.match(self.text[line_start:line_end]):
                    return start, end
                cell_start = self.text.rfind("|", line_start, place) + 1
                cell_end = self.text.find("|", place, line_end)
                return cell_start, line_end if cell_end < 0 else cell_end
        return 0, len(self.text)

    def _line(self, place: int) -> tuple[int, int]:
        start = self.text.rfind("\n", 0, place) + 1
        end = self.text.find("\n", place)
        return start, len(self.text) if end < 0 else end

    def _table_cells(self, place: int) -> list[tuple[int, int]]:
        """Return the header cell and the first cell of the row of a table cell."""
        start, end = self._line(place)
        if not _TABLE_ROW_RE.match(self.text[start:end]):
            return []
        column = self.text.count("|", start, place)
        first = (
            self.text.index("|", start) + 1,
            self.text.index("|", self.text.index("|", start) + 1),
        )
        header = start
        while header > 0:
            above, above_end = self._line(header - 1)
            if not _TABLE_ROW_RE.match(self.text[above:above_end]):
                break
            header = above
        header_end = self._line(header)[1]
        bars = [m.start() for m in re.finditer(r"\|", self.text[header:header_end])]
        cells = []
        if 0 < column < len(bars) and header != start:
            cells.append((header + bars[column - 1] + 1, header + bars[column]))
        return [*cells, first]

    def _chain(self, number: TextNumber) -> tuple[int, int]:
        """Return the index of ``number`` in its list of numbers and the length of the list."""
        values = [n for n in self.numbers if n.kind is not NumberKind.LABEL]
        index = first = last = values.index(number)
        while first > 0 and is_joined(self.text, values[first - 1], values[first]):
            first -= 1
        while last + 1 < len(values) and is_joined(self.text, values[last], values[last + 1]):
            last += 1
        return index - first, last - first + 1

    def quantity(self, number: TextNumber) -> NamedQuantity:
        """Return the kinds of quantity that the text names for ``number``."""
        start, end = self.sentence(number.start)
        found = self._quantity_in(number, start, end)
        if found.binding is Binding.NONE:
            for cell_start, cell_end in self._table_cells(number.start):
                terms = [t for t in self._terms if cell_start <= t.start < cell_end]
                if terms:
                    last = terms[-1]
                    return NamedQuantity(
                        frozenset(t.name for t in terms), Binding.TIGHT, last.start, last.end
                    )
        return found

    def _quantity_in(self, number: TextNumber, start: int, end: int) -> NamedQuantity:
        before = [t for t in self._terms if start <= t.start and t.end <= number.start]
        after = [t for t in self._terms if number.end <= t.start and t.end <= end]
        index, count = self._chain(number)
        if before:
            chain_start = self._chain_start(number, index)
            nearest = before[-1]
            group = [nearest]
            for term in reversed(before[:-1]):
                if not _AND_GAP_RE.fullmatch(self.text, term.end, group[0].start):
                    break
                group.insert(0, term)
            is_tight = _TIGHT_GAP_RE.fullmatch(self.text, nearest.end, chain_start) is not None
            if is_tight:
                if len(group) == count and count > 1:
                    group = [group[index]]
                elif len(group) > count:
                    group = group if count == 1 else group[-count:]
                kinds = frozenset(term.name for term in group)
                return NamedQuantity(kinds, Binding.TIGHT, nearest.start, nearest.end)
        if after and _AFTER_GAP_RE.fullmatch(self.text, number.end, after[0].start):
            term = after[0]
            return NamedQuantity(frozenset({term.name}), Binding.TIGHT, term.start, term.end)
        for terms, binding in ((before[::-1], Binding.BEFORE), (after, Binding.AFTER)):
            for term in terms:
                if _fits_unit(term.name, number):
                    return NamedQuantity(frozenset({term.name}), binding, term.start, term.end)
        return NamedQuantity()

    def _chain_start(self, number: TextNumber, index: int) -> int:
        values = [n for n in self.numbers if n.kind is not NumberKind.LABEL]
        return values[values.index(number) - index].start

    def only_quantity(self) -> frozenset[str]:
        """Return the kind of result the text asks for, when it names exactly one."""
        kinds = {term.name for term in self._terms} - GENERIC_KINDS.keys()
        kinds -= GENERIC_KINDS["size"]
        return frozenset(kinds) if len(kinds) == 1 else frozenset()

    def objects(self, number: TextNumber, named: NamedQuantity) -> tuple[frozenset[str], bool]:
        """Return the parts named with ``number`` and whether they are tied to its quantity."""
        start, end = self.sentence(number.start)
        if named.binding is not Binding.NONE:
            tight = {
                term.name
                for term in self._object_terms
                if re.fullmatch(r" |'s ", self.text[term.end : named.start])
            }
            for term in self._object_terms:
                limit = number.start if number.start > named.end else end
                if named.end <= term.start < limit and _OF_GAP_RE.fullmatch(
                    self.text, named.end, term.start
                ):
                    tight.add(term.name)
                    break
            if tight:
                return frozenset(tight), True
        spans = [(start, end), *self._table_cells(number.start)]
        for cell_start, cell_end in spans:
            found = {t.name for t in self._object_terms if cell_start <= t.start < cell_end}
            if found:
                return frozenset(found), False
        return frozenset(), False

    def labels(self, number: TextNumber) -> tuple[TextNumber, ...]:
        """Return the numbered parts that ``number`` can belong to; empty when none is named."""
        start, end = self.sentence(number.start)
        inside = [label for label in self._labels if start <= label.start < end]
        after = [label for label in inside if label.start >= number.end]
        if after and self._links_to(number, after[0]):
            return (after[0],)
        before = [label for label in inside if label.end <= number.start]
        if before:
            return self._label_group(number, before)
        for cell_start, cell_end in self._table_cells(number.start):
            if cell := [n for n in self._labels if cell_start <= n.start < cell_end]:
                return tuple(cell)
        if after:
            return (after[0],)
        # "Zone 2 is thin. Its modulus is 12 mm": the part of the sentence before, unless this
        # one names a part itself.
        if any(start <= term.start < end for term in self._object_terms):
            return ()
        paragraph = self.text.rfind("\n\n", 0, start) + 1
        carried = [label for label in self._labels if paragraph <= label.start < start]
        return (carried[-1],) if carried else ()

    def _links_to(self, number: TextNumber, label: TextNumber) -> bool:
        return _LINK_GAP_RE.fullmatch(self.text, number.end, label.start) is not None

    def _label_group(
        self, number: TextNumber, before: Sequence[TextNumber]
    ) -> tuple[TextNumber, ...]:
        group = [before[-1]]
        for label in reversed(before[:-1]):
            if not is_joined(self.text, label, group[0]):
                break
            group.insert(0, label)
        index, count = self._chain(number)
        if len(group) == count and count > 1:
            return (group[index],)
        return tuple(group)

    def qualifiers(self, number: TextNumber, named: NamedQuantity) -> frozenset[str]:
        """Return the words such as "required" that stand with the quantity of ``number``."""
        start, _ = self.sentence(number.start)
        found = set()
        for name, pattern in _QUALIFIERS.items():
            for match in pattern.finditer(self.text, start):
                if name == _LIMIT:
                    if match.end() <= number.start and _LIMIT_GAP_RE.fullmatch(
                        self.text, match.end(), number.start
                    ):
                        found.add(name)
                elif named.binding is not Binding.NONE and re.fullmatch(
                    rf" (?:(?:{_OBJECT}|\w+) )?", self.text[match.end() : named.start]
                ):
                    found.add(name)
        return frozenset(found)


def _fits_unit(kind: str, number: TextNumber) -> bool:
    exponents = () if number.unit is None else number.unit.exponents
    kinds = GENERIC_KINDS.get(kind, frozenset({kind}))
    return any(unit_exponents(KINDS[k].unit) == exponents for k in kinds)
