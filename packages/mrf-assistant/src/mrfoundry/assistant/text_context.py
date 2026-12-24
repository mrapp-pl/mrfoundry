"""What a text says about its numbers: the quantity, the part of the casting and the limits.

This is a set of word patterns, not an understanding of the text. So it is strict: every number
gets the words that stand next to it (its *phrase*), and every word of the phrase must be in the
word lists. A word that is not known can change the meaning ("increase the height **by** 12 mm"),
so it is reported in :attr:`Description.unknown_words` and the number check rejects the number.

The phrase of a number
----------------------

* It lies in one sentence, one line or one table cell.
* Words between two numbers are split at the first comma, bracket or joining word ("and",
  "above", "than"): what stands before it belongs to the first number, the rest to the second.
* It starts after the last comma before the number, and ends at the first comma, dash or
  subordinate clause ("because", "which") after it.
* The numbers of a list or a range ("4 to 8 mm") share one phrase. A list of quantities or parts
  of the same length is dealt out in order: "zones 1 and 2 have moduli of 4 and 8 mm".

What the phrase does not name is taken from the words before it: the same sentence, the header
and the first cell of a table, and then the last sentence or heading that names a part.
"""

import itertools
import re
from bisect import bisect_left, bisect_right
from collections.abc import Sequence
from dataclasses import dataclass
from functools import cached_property
from typing import Final

from mrfoundry.assistant.lexicon import LEXICONS, OBJECT_WORDS, QUANTITY_WORDS, any_of
from mrfoundry.assistant.lexicon_types import GENERIC_KINDS, KINDS
from mrfoundry.assistant.text_numbers import (
    AnswerLanguage,
    NumberKind,
    TextNumber,
    is_joined,
    named_units,
)
from mrfoundry.assistant.text_tables import TextTables
from mrfoundry.assistant.text_units import unit_exponents

__all__ = ["Description", "TextContext", "fits_unit", "label_object"]

_SAME_NUMBERS: Final = {"hot_spot": "zone"}
"""A hot spot and its feeding zone have the same number."""


def label_object(name: str) -> str:
    """Return the part whose numbers ``name`` uses."""
    return _SAME_NUMBERS.get(name, name)


@dataclass(frozen=True, slots=True)
class Description:
    """What the text says about one number."""

    kinds: frozenset[str] = frozenset()
    """Quantities, keys of :data:`~mrfoundry.assistant.lexicon_types.KINDS` or of
    :data:`~mrfoundry.assistant.lexicon_types.GENERIC_KINDS`."""
    objects: frozenset[str] = frozenset()
    """The part it belongs to; more than one when the text names several."""
    labels: frozenset[tuple[str, int]] = frozenset()
    """The numbers of these parts, e.g. ``("zone", 2)``."""
    other_labels: frozenset[tuple[str, int]] = frozenset()
    """The numbers of further parts next to the number: "the riser on zone 2"."""
    marks: frozenset[str] = frozenset()
    """Words that tell two quantities of one kind apart, such as "required"."""
    counted: frozenset[str] = frozenset()
    """Parts named right after the number: ``2 risers``."""
    noun: str = ""
    """The word right after the number, in lower case."""
    unknown_words: tuple[str, ...] = ()
    comparison: int = 0
    """-1 after "below", 1 after "above", else 0."""
    is_called_calculated: bool = False
    is_called_given: bool = False
    """The text says that it is a number of the user: ``your 72 mm part``."""
    is_part_carried: bool = False
    """An earlier sentence or a heading names the part, not the sentence of the number."""


@dataclass(frozen=True, slots=True)
class _Term:
    start: int
    end: int
    name: str


@dataclass(frozen=True, slots=True)
class _Phrase:
    """Spans of the words of a number: before it, after it, and all from the number before."""

    sentence: tuple[int, int]
    before: tuple[int, int]
    after: tuple[int, int]
    since: int
    """Where the words between the number before and this one start."""
    previous: TextNumber | None


def _of_all(field: str) -> str:
    return "|".join(getattr(lexicon, field) for lexicon in LEXICONS.values())


_SENTENCE_END_RE: Final = re.compile(r"\n|[;!?.](?= |\n|$)")
_ABBREVIATION_RE: Final = re.compile(
    # After a number, "min." ends the sentence: it is the symbol of a minute.
    rf"(?<!\w)(?:{_of_all('abbreviations')}|(?<!\d)(?<!\d )min)$",
    re.IGNORECASE,
)
_ABBREVIATION_LENGTH: Final = 8
_SPLIT_RE: Final = re.compile(
    r"[,(\u2013\u2014\u2192|/]|(?<!\w)"
    rf"(?:{_of_all('below')}|{_of_all('above')}|{_of_all('splitters')})(?!\w)",
    re.IGNORECASE,
)
_BEFORE_CUT_RE: Final = re.compile(r", (?![^,]*\)[^(]*$)")
_AFTER_CUT_RE: Final = re.compile(
    rf"[,(:\u2013\u2014\u2192]|(?<!\w)(?:{_of_all('clause_starts')}"
    # "The modulus (12 mm) is smaller than that of ...": a comparison with something else.
    rf"|(?:{_of_all('be_words')}) (?:{_of_all('below')}|{_of_all('above')}))(?!\w)",
    re.IGNORECASE,
)
_PART_AFTER_RE: Final = re.compile(r" \([^()\n]{1,60}\)")
_AND_GAP_RE: Final = re.compile(
    r" ?(?:,|/|&)? ?(?:(?:and|or|i|oraz|lub|x) )?(?:the |its |a |an )?", re.IGNORECASE
)
_OF_GAP_RE: Final = re.compile(rf"(?:[ :]|(?<!\w)(?:{_of_all('of_words')})(?!\w))*+", re.IGNORECASE)
_POSSESSIVE_GAP_RE: Final = re.compile(r" |'s |' |: ?")
_WORD_RE: Final = re.compile(r"(?<!')[^\W\d_]+(?:'[^\W\d_]+)?|(?<=')(?!s\b)[^\W\d_]+")
"""A word. The ending of a possessive ("riser's") is none."""
_SYMBOL_RE: Final = re.compile(
    r"[^\w\s.,;:()\[\]\-\u2013\u2014'\"\u201c\u201d\u201e/="
    r"\u2248~<>\u2264\u2265%\u00b0#*?!\u2192|x\u26a0\ufe0f]"
)
_BELOW_RE: Final = re.compile(rf"[<\u2264]|(?<!\w)(?:{_of_all('below')})(?!\w)", re.IGNORECASE)
_ABOVE_RE: Final = re.compile(rf"[>\u2265]|(?<!\w)(?:{_of_all('above')})(?!\w)", re.IGNORECASE)
_CALCULATED_RE: Final = any_of("calculated")
_BY_USER_RE: Final = re.compile(
    rf"(?<!\w)(?:{_of_all('by_user')})(?: (?:{_of_all('copula')}))* $", re.IGNORECASE
)


def _mark_pattern(name: str) -> re.Pattern[str]:
    words = "|".join(lex.marks[name] for lex in LEXICONS.values() if name in lex.marks)
    return re.compile(rf"(?<!\w)(?:{words})(?!\w)", re.IGNORECASE)


_MARKS: Final = {
    name: _mark_pattern(name)
    for name in dict.fromkeys(name for lexicon in LEXICONS.values() for name in lexicon.marks)
}
_COMPOSITES: Final = {("neck", "riser"): _OF_GAP_RE, ("riser", "neck"): _POSSESSIVE_GAP_RE}
"""Two parts named together that mean the neck, and the words between them: "riser neck"."""


def _known_words(language: AnswerLanguage) -> re.Pattern[str]:
    lexicon = LEXICONS[language]
    patterns = [
        *(word.pattern.pattern for word in OBJECT_WORDS),
        *(word.pattern.pattern for word in QUANTITY_WORDS),
        *(pattern.pattern for pattern in _MARKS.values()),
        _BELOW_RE.pattern,
        _ABOVE_RE.pattern,
        _CALCULATED_RE.pattern,
        rf"(?<!\w)(?:{lexicon.plain}|{lexicon.label_signs}|{lexicon.warning})(?!\w)",
    ]
    return re.compile("|".join(patterns), re.IGNORECASE)


_KNOWN: Final = {language: _known_words(language) for language in ("en", "pl")}


def _find_terms(text: str) -> tuple[_Term, ...]:
    """Find the words for quantities. Of two that overlap, the longer one counts."""
    found = [
        _Term(*match.span(), word.kind)
        for word in QUANTITY_WORDS
        for match in word.pattern.finditer(text)
    ]
    found.sort(key=lambda term: (term.start - term.end, term.start))
    chosen: list[_Term] = []
    taken: set[int] = set()
    for term in found:
        places = range(term.start, term.end)
        if taken.isdisjoint(places):
            chosen.append(term)
            taken.update(places)
    return tuple(sorted(chosen, key=lambda term: term.start))


def _inside[T: (_Term, TextNumber)](items: Sequence[T], *spans: tuple[int, int]) -> list[T]:
    """Return the items inside one of the spans, in the order of the text."""
    found: list[T] = []
    for start, end in sorted(set(spans)):
        first = bisect_left(items, start, key=lambda item: item.start)
        for item in itertools.islice(items, first, None):
            if item.start >= end:
                break
            if item.end <= end:
                found.append(item)
    return found


def _key(number: TextNumber) -> tuple[int, int]:
    return number.start, number.end


class TextContext:
    """Looks up the words around the numbers of one text."""

    def __init__(
        self, text: str, numbers: Sequence[TextNumber], language: AnswerLanguage = "en"
    ) -> None:
        self.text = text
        self.numbers = tuple(numbers)
        self._known = _KNOWN[language]
        self._labels = tuple(n for n in numbers if n.kind is NumberKind.LABEL)
        self._values = tuple(
            n
            for n in numbers
            if n.kind in (NumberKind.VALUE, NumberKind.RELATIVE, NumberKind.UNREADABLE)
        )
        self._place = {_key(number): index for index, number in enumerate(self._values)}
        self._described: list[Description] = []
        """Of the values, from the first one on."""
        self._chains: dict[tuple[int, int], tuple[TextNumber, ...]] = {}
        self._phrases: dict[tuple[int, int], _Phrase] = {}

    # --- Words and sentences ---------------------------------------------------------------

    @cached_property
    def _terms(self) -> tuple[_Term, ...]:
        taken = {place for number in self.numbers for place in range(number.start, number.end)}
        return tuple(t for t in _find_terms(self.text) if t.start not in taken)

    @cached_property
    def _named_units(self) -> tuple[tuple[int, int], ...]:
        return named_units(self.text)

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

    @cached_property
    def _sentence_of(self) -> dict[int, int]:
        """Return the index of the sentence for the start of every number."""
        found, index = {}, 0
        for number in self.numbers:
            while self._sentences[index][1] <= number.start and index + 1 < len(self._sentences):
                index += 1
            found[number.start] = index
        return found

    def _is_inside(self, point: int, start: int) -> bool:
        """Whether a point ends an abbreviation or an ordinal (``2. strefa``), no sentence."""
        if _ABBREVIATION_RE.search(self.text, max(start, point - _ABBREVIATION_LENGTH), point):
            return True
        following = self.text[point + 1 : point + 3].lstrip(" ")[:1]
        return self.text[point - 1 : point].isdigit() and following.islower()

    @cached_property
    def _cells(self) -> dict[int, tuple[tuple[int, int], ...]]:
        """Return the own cell, the header cell and the first cell of a number in a table."""
        tables = TextTables(self.text)
        return {
            number.start: tuple(cell for cell in cells if cell is not None)
            for number in self.numbers
            if (cells := tables.cells(number.start))
        }

    def sentence(self, number: TextNumber) -> tuple[int, int]:
        """Return the sentence, the line or the table cell of ``number``."""
        if cells := self._cells.get(number.start):
            return cells[0]
        return self._sentences[self._sentence_of[number.start]]

    # --- The phrase of a number ------------------------------------------------------------

    def chain(self, number: TextNumber) -> tuple[TextNumber, ...]:
        """Return the list or the range that ``number`` is a part of, itself included."""
        if _key(number) not in self._chains:
            chain = self._find_chain(number)
            self._chains |= dict.fromkeys(map(_key, chain), chain)
        return self._chains[_key(number)]

    def _find_chain(self, number: TextNumber) -> tuple[TextNumber, ...]:
        first = last = self._place[_key(number)]
        start, end = self.sentence(number)
        values = self._values
        while (
            first > 0
            and values[first - 1].start >= start
            and is_joined(self.text, values[first - 1], values[first])
        ):
            first -= 1
        while (
            last + 1 < len(values)
            and values[last + 1].end <= end
            and is_joined(self.text, values[last], values[last + 1])
        ):
            last += 1
        return values[first : last + 1]

    def _split(self, start: int, end: int) -> int:
        """Return where the words between two numbers change from the first to the second."""
        gap = _SPLIT_RE.search(self.text, start, end)
        return start if gap is None else gap.start()

    def _phrase(self, chain: Sequence[TextNumber]) -> _Phrase:
        key = _key(chain[0])
        if key not in self._phrases:
            self._phrases[key] = self._find_phrase(chain)
        return self._phrases[key]

    def _find_phrase(self, chain: Sequence[TextNumber]) -> _Phrase:
        start, end = self.sentence(chain[0])
        first, last = self._place[_key(chain[0])], self._place[_key(chain[-1])]
        previous = (
            self._values[first - 1] if first and self._values[first - 1].start >= start else None
        )
        following = (
            self._values[last + 1]
            if last + 1 < len(self._values) and self._values[last + 1].start < end
            else None
        )
        since = start if previous is None else self._end_of(previous)
        last_end = self._end_of(chain[-1])
        before = since if previous is None else self._split(since, chain[0].start)
        for cut in _BEFORE_CUT_RE.finditer(self.text, before, chain[0].start):
            if self._has_term((cut.end(), chain[0].start)):
                before = cut.end()
        after = end if following is None else self._split(last_end, following.start)
        if cut_after := _AFTER_CUT_RE.search(self.text, last_end, after):
            after = cut_after.start()
        closing = self.text.find(")", chain[-1].end, after)
        opening = self.text.rfind("(", start, chain[0].start)
        if closing >= 0 and opening >= 0 and self._has_term((opening, chain[0].start)):
            after = closing  # "zone 3 (modulus 23.1 mm) is fed by the riser"
        return _Phrase(
            (start, end), (before, chain[0].start), (chain[-1].end, after), since, previous
        )

    def _end_of(self, number: TextNumber) -> int:
        """Return where ``number`` ends with the part named after it: ``12 mm (zone 1)``."""
        match = _PART_AFTER_RE.match(self.text, number.end)
        if match is None or not _inside(self._labels, match.span()):
            return number.end
        return number.end if _inside(self._values, match.span()) else match.end()

    def _has_term(self, *spans: tuple[int, int]) -> bool:
        return bool(
            _inside(self._terms, *spans)
            or _inside(self._object_terms, *spans)
            or _inside(self._labels, *spans)
            or self._marks(*spans)
        )

    def _marks(self, *spans: tuple[int, int]) -> frozenset[str]:
        return frozenset(term.name for term in _inside(self._mark_terms, *spans))

    @cached_property
    def _mark_terms(self) -> tuple[_Term, ...]:
        """Return the marks, without the words inside a longer term: "pour" of "pour time"."""
        longer = {
            place: (term.start, term.end)
            for term in (*self._terms, *self._object_terms)
            for place in range(term.start, term.end)
        }

        def is_inside(start: int, end: int) -> bool:
            a, b = longer.get(start, (start, end))
            return end <= b and end - start < b - a

        found = [
            _Term(*match.span(), name)
            for name, pattern in _MARKS.items()
            for match in pattern.finditer(self.text)
            if not is_inside(*match.span())
        ]
        return tuple(sorted(found, key=lambda term: term.start))

    def _unknown_words(self, *spans: tuple[int, int]) -> tuple[str, ...]:
        found: list[str] = []
        for start, end in spans:
            piece = list(self.text[start:end])
            blanks = [(number.start, number.end) for number in _inside(self.numbers, (start, end))]
            blanks += [(a, b) for a, b in self._named_units if start <= a and b <= end]
            for a, b in blanks:
                piece[a - start : b - start] = " " * (b - a)
            plain = self._known.sub(lambda match: " " * len(match[0]), "".join(piece))
            found += [m[0] for m in _WORD_RE.finditer(plain) if m[0] != "x"]
            found += _SYMBOL_RE.findall(plain)
        return tuple(found)

    # --- The description -------------------------------------------------------------------

    def describe(self, number: TextNumber) -> Description:
        """Return what the text says about a value."""
        # The numbers before come first, so that a long text needs no deep recursion.
        place = self._place[_key(number)]
        while len(self._described) <= place:
            self._described.append(self._describe(self._values[len(self._described)]))
        return self._described[place]

    def only_quantity(self) -> frozenset[str]:
        """Return the kind of result the text asks for, when it names exactly one."""
        kinds = {term.name for term in self._terms} - GENERIC_KINDS.keys()
        kinds -= GENERIC_KINDS["size"]
        return frozenset(kinds) if len(kinds) == 1 else frozenset()

    def only_part(self) -> tuple[frozenset[str], frozenset[tuple[str, int]]]:
        """Return the part the text asks for with its number, when it names exactly one."""
        objects = frozenset(term.name for term in self._object_terms)
        labels = frozenset(
            (label_object(label.object_name), int(label.value))
            for label in self._labels
            if label.object_name is not None and label.value is not None
        )
        return (objects, labels) if len(objects) == 1 and len(labels) <= 1 else (frozenset(),) * 2

    def names_quantity_before(self, number: TextNumber) -> bool:
        """Whether a quantity stands before ``number`` in its sentence."""
        return bool(_inside(self._terms, (self.sentence(number)[0], number.start)))

    def compared_with(self, number: TextNumber) -> TextNumber | None:
        """Return the value before ``number`` in the sentence, when it has the same dimension."""
        previous = self._phrase(self.chain(number)).previous
        if previous is None or previous.kind is not NumberKind.VALUE:
            return None
        units = [None if n.unit is None else n.unit.exponents for n in (previous, number)]
        return previous if units[0] == units[1] else None

    def _describe(self, number: TextNumber) -> Description:
        chain = self.chain(number)
        phrase = self._phrase(chain)
        index, count = chain.index(number), len(chain)
        own = (phrase.before, phrase.after)
        cells = self._cells.get(number.start, ())[1:]
        named = self._has_term(*own)
        inherited = (
            self._described[self._place[_key(phrase.previous)]]
            if phrase.previous is not None
            else Description()
        )
        kinds = (
            self._kinds(phrase, index, count, number)
            or (inherited.kinds if self._has_kind_for(inherited.kinds, number) else frozenset())
            or self._kinds_in(number, (phrase.sentence[0], phrase.before[0]))
            or self._cell_kinds(cells)
            or self._introduced_kinds(phrase.sentence[0], number)
        )
        objects, labels = self._parts(phrase, index, count, cells, inherited)
        is_carried = False
        if not objects:
            objects, labels = self._part_before(phrase.sentence[0], inherited)
            is_carried = bool(objects)
        elif objects == inherited.objects and not self._head(*own):
            is_carried = inherited.is_part_carried
        marks = self._marks(*own, *cells)
        is_next = objects == inherited.objects and not _inside(self._terms, *own)
        if not named or (is_next and kinds == inherited.kinds):
            marks |= inherited.marks
        between = (phrase.since, number.start)
        comparison = -1 if _BELOW_RE.search(self.text, *between) else 0
        comparison = comparison or (1 if _ABOVE_RE.search(self.text, *between) else 0)
        noun = re.compile(r"[ -]?([^\W\d_]+)").match(self.text, number.end)
        return Description(
            kinds,
            objects,
            labels,
            self._all_labels(*own, *cells) - labels,
            marks,
            self._counted(number),
            "" if noun is None else noun[1].lower(),
            self._unknown_words(*own, *cells),
            comparison,
            _CALCULATED_RE.search(self.text, *phrase.before) is not None,
            _BY_USER_RE.search(self.text, *phrase.before) is not None,
            is_carried,
        )

    def _kinds(self, phrase: _Phrase, index: int, count: int, number: TextNumber) -> frozenset[str]:
        after = _inside(self._terms, phrase.after)
        after = [t for t in after if t.name not in GENERIC_KINDS] or after
        before = _inside(self._terms, phrase.before)
        before = [t for t in before if t.name not in GENERIC_KINDS] or before
        if after and re.fullmatch(
            rf"[ -](?:(?:{_of_all('quantity_link')}) )?",
            self.text[phrase.after[0] : after[0].start],
        ):
            return frozenset({after[0].name})
        if before:
            group = [before[-1]]
            for term in reversed(before[:-1]):
                if not _AND_GAP_RE.fullmatch(self.text, term.end, group[0].start):
                    break
                group.insert(0, term)
            if len(group) == count > 1:
                return frozenset({group[index].name})
            return frozenset(term.name for term in group)
        return frozenset(term.name for term in after)

    def _kinds_in(self, number: TextNumber, span: tuple[int, int]) -> frozenset[str]:
        """Return the nearest kind in earlier words of the sentence that has the unit."""
        for term in reversed(_inside(self._terms, span)):
            if self._has_kind_for(frozenset({term.name}), number):
                return frozenset({term.name})
        return frozenset()

    @staticmethod
    def _has_kind_for(kinds: frozenset[str], number: TextNumber) -> bool:
        return any(fits_unit(kind, number) for kind in kinds)

    def _cell_kinds(self, cells: Sequence[tuple[int, int]]) -> frozenset[str]:
        for cell in cells:
            if terms := _inside(self._terms, cell):
                specific = [t for t in terms if t.name not in GENERIC_KINDS] or terms
                return frozenset(term.name for term in specific)
        return frozenset()

    def _introduced_kinds(self, start: int, number: TextNumber) -> frozenset[str]:
        """Return the kind named by the line that introduces a list: ``The moduli are:``."""
        end = self.text.rfind(":\n", 0, start)
        if end < 0:
            return frozenset()
        line = (self.text.rfind("\n", 0, end) + 1, end)
        items = self.text[end + 2 : start]
        if re.search(r"\n\s*\n", items.strip("\n")) or _inside(self._terms, (end, start)):
            return frozenset()
        kinds = frozenset(term.name for term in _inside(self._terms, line))
        return kinds if len(kinds) == 1 and self._has_kind_for(kinds, number) else frozenset()

    def _head(self, *spans: tuple[int, int]) -> frozenset[str]:
        """Return the part that a quantity in ``spans`` belongs to, else the first part."""
        found = _inside(self._object_terms, *spans)
        if not found:
            labels = _inside(self._labels, *spans)  # a number in a column of zones
            return frozenset({labels[0].object_name} if labels and labels[0].object_name else ())
        groups = [[found[0]]]
        for term in found[1:]:
            gap = self.text[groups[-1][-1].end : term.start]
            gap_re = _COMPOSITES.get((groups[-1][-1].name, term.name))
            if gap_re is not None and gap_re.fullmatch(gap):
                groups[-1] = [_Term(groups[-1][-1].start, term.end, "neck")]
            elif _AND_GAP_RE.fullmatch(gap):
                groups[-1].append(term)
            else:
                groups.append([term])
        for term in reversed(_inside(self._terms, *spans)):
            for group in groups:
                if _POSSESSIVE_GAP_RE.fullmatch(self.text, group[-1].end, term.start) or (
                    group[0].start >= term.end
                    and _OF_GAP_RE.fullmatch(self.text, term.end, group[0].start)
                ):
                    return frozenset(item.name for item in group)
        return frozenset(item.name for item in groups[0])

    def _parts(
        self,
        phrase: _Phrase,
        index: int,
        count: int,
        cells: Sequence[tuple[int, int]],
        inherited: Description,
    ) -> tuple[frozenset[str], frozenset[tuple[str, int]]]:
        """Return the part and its numbers, from the phrase or the words before it."""
        for spans in ((phrase.before, phrase.after), *((cell,) for cell in cells)):
            if objects := self._head(*spans):
                labels = self._numbered(objects, spans, index, count)
                return objects, labels or self._carried(objects, phrase.sentence[0], inherited)
        if inherited.objects:
            return inherited.objects, inherited.labels
        if objects := self._head((phrase.sentence[0], phrase.before[0])):
            span = (phrase.sentence[0], phrase.before[0])
            labels = self._numbered(objects, (span,), index, count)
            return objects, labels or self._carried(objects, phrase.sentence[0], inherited)
        return frozenset(), frozenset()

    def _part_before(
        self, place: int, inherited: Description
    ) -> tuple[frozenset[str], frozenset[tuple[str, int]]]:
        """Return the part that the last sentence or heading before ``place`` names."""
        for start, end in reversed(self._sentences_before(place)):
            if objects := self._head((start, end)):
                labels = self._numbered(objects, ((start, end),), 0, 1)
                return objects, labels or self._carried(objects, start, inherited)
        return frozenset(), frozenset()

    def _sentences_before(self, place: int) -> tuple[tuple[int, int], ...]:
        """Return the sentences before ``place``, only the last ones of a long text."""
        found = [span for span in self._sentences if span[1] <= place]
        return tuple(found[-_CARRY_SENTENCES:])

    def _numbered(
        self,
        objects: frozenset[str],
        spans: Sequence[tuple[int, int]],
        index: int,
        count: int,
    ) -> frozenset[tuple[str, int]]:
        names = {label_object(name) for name in objects}
        labels = [
            (label_object(label.object_name), int(label.value))
            for label in _inside(self._labels, *spans)
            if label.object_name is not None
            and label.value is not None
            and label_object(label.object_name) in names
        ]
        if len(labels) == count > 1:
            return frozenset({labels[index]})
        return frozenset(labels)

    def _all_labels(self, *spans: tuple[int, int]) -> frozenset[tuple[str, int]]:
        found = frozenset(
            (label_object(label.object_name), int(label.value))
            for label in _inside(self._labels, *spans)
            if label.object_name is not None and label.value is not None
        )
        parts = {name for name, _ in found}
        return found if len(parts) == len(found) else frozenset()  # else a list of parts

    def _carried(
        self, objects: frozenset[str], place: int, inherited: Description
    ) -> frozenset[tuple[str, int]]:
        """Return the number of a part named without one: ``This zone``."""
        names = {label_object(name) for name in objects}
        if same := frozenset(label for label in inherited.labels if label[0] in names):
            return same
        for label in reversed(self._labels):
            if (
                label.end <= place
                and label.object_name is not None
                and label.value is not None
                and label_object(label.object_name) in names
            ):
                return frozenset({(label_object(label.object_name), int(label.value))})
        return frozenset()

    def _counted(self, number: TextNumber) -> frozenset[str]:
        """Return the parts a count stands for: ``2 feeding zones``, ``number of zones: 2``."""
        after = _COUNTED_GAP_RE.match(self.text, number.end)
        assert after is not None  # it also matches the empty text
        first = bisect_right(self._object_terms, number.end, key=lambda term: term.start)
        found = {
            term.name
            for term in itertools.takewhile(
                lambda term: term.start <= after.end(),
                itertools.islice(self._object_terms, first, None),
            )
        }
        if found:
            return frozenset(found)
        start, _ = self.sentence(number)
        if match := _NUMBER_OF_RE.search(self.text, start, number.start):
            return frozenset(t.name for t in _inside(self._object_terms, match.span()))
        return frozenset()


_CARRY_SENTENCES: Final = 40
"""How far a heading is carried. It only bounds the run time: a longer way gives no part."""
_COUNTED_GAP_RE: Final = re.compile(
    rf"(?:[ -](?:(?:{_of_all('count_adjectives')}) )*+)?", re.IGNORECASE
)
_NUMBER_OF_RE: Final = re.compile(
    rf"(?:{_of_all('number_of')})(?: [^\W\d]+){{1,3}} ?(?:{_of_all('copula')}|:|=)? ?$",
    re.IGNORECASE,
)


def fits_unit(kind: str, number: TextNumber) -> bool:
    """Whether a quantity of ``kind`` can have the unit of ``number``."""
    exponents = () if number.unit is None else number.unit.exponents
    kinds = GENERIC_KINDS.get(kind, frozenset({kind}))
    return any(unit_exponents(KINDS[k].unit) == exponents for k in kinds)
