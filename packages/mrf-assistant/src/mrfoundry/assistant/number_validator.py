"""Checks that every number of an answer comes from the call log (rule 6 in AGENTS.md).

:func:`check_answer` takes the answer, the log of the tool calls and what the user wrote. It
returns every number of the answer with its place and its source, and rejects the answer when a
number has none. The check uses fixed rules only: no language model, no network, no randomness.

Accepting a wrong number is the dangerous error, so every rule rejects in doubt.

When a number has a source
--------------------------

A number is accepted when one entry of the log passes all of these:

1. **Unit.** The unit in the text has the dimension of the logged quantity. A logged quantity
   with a unit needs one in the text. Degrees Celsius have the offset for a temperature and
   none for a temperature difference.
2. **Rounding.** The logged value, converted to the unit in the text, is ``v``; the text shows
   ``s`` with a last digit of the size ``q``. Then ``|v - s| <= q / 2`` (a tie may go either way),
   and ``s`` shows at least :data:`MIN_SIGNIFICANT_DIGITS` significant digits. A number that is
   equal to ``v`` may have fewer. All zeros at the end count as shown digits: 1200 is no
   rounding of 1234. A fraction, a power of ten and a count must be equal to ``v``.
3. **Limits.** For every limit ``L`` of the value in the same result (the bounds of its validity
   range, a logged limit of the same quantity, and zero): when ``v`` is not equal to ``L``,
   ``s`` lies on the same side of ``L`` as ``v`` and is not equal to ``L``. So a velocity of
   0.504 m/s above a limit of 0.5 m/s cannot be shown as 0.50 m/s.
4. **Comparison.** After "less than" or "above" the logged value is on that side of ``s`` or
   equal to it.
5. **Name.** The words of the number (its phrase, :mod:`mrfoundry.assistant.text_context`) name
   the quantity, unless its unit belongs to one quantity only, as m/s does. Every word that
   tells quantities apart ("required", "liquidus") must fit the name of the entry, and the other
   way round: a required modulus must be called required. The part and its number fit. A limit
   must be called a limit.
6. **One meaning.** No other value of the log fits the same words. "The modulus is 12 mm" is
   rejected when zones 1 and 2 have different moduli. Two tools that return the same quantity
   (the volume of the voxels and that of the surface) do not exclude each other.
7. **Known words.** Every word of the phrase is in the word lists
   (:mod:`mrfoundry.assistant.lexicon`). "Increase the height by 12 mm" is rejected, although
   12 mm is the height. This also rejects right answers in unusual words, so the instructions of
   the model must ask for plain sentences; :attr:`CheckedNumber.detail` gives the word.

An input of a call is no source, because the language model chose it. The same holds for its
copy in the output. A number the user gave is accepted when it is repeated exactly, in the same or
a converted unit, for the same quantity and part; it is marked :attr:`Verdict.GIVEN_BY_USER`.
A number that the engineer entered in the application follows the same rules and is marked
:attr:`Verdict.ENTERED`; it is rejected when the text before it calls it calculated.
A date is accepted when the user or a text in the log has it.

An answer that uses a result with a warning must tell the reader about a warning, in a sentence
without a negation.

What the check cannot find
--------------------------

* A right number in a wrong statement without a number of its own: a wrong conclusion, or a
  condition in another clause ("if you change the alloy, the modulus is 12 mm").
* A wrong comparison in words that are not in the word lists.
* Another warning than the one of the result.
* A wrong value that rounds to the same digits, or an invented one that is equal by chance to
  the logged value of the quantity it names.
* Statements without numbers ("no hot spots were found"), and a part that only such a statement
  names ("this riser is for zone 1; its diameter is 120 mm").
* A number word that no list has ("fourty") and that has no unit.
"""

import re
from collections.abc import Collection, Sequence
from dataclasses import dataclass, replace
from enum import StrEnum
from fractions import Fraction
from typing import Final

from mrfoundry.assistant.call_log import CallLog
from mrfoundry.assistant.lexicon import any_of
from mrfoundry.assistant.lexicon_types import (
    GENERIC_KINDS,
    IMPLIED_MARKS,
    KINDS,
    OPTIONAL_MARKS,
    WEAK_MARKS,
)
from mrfoundry.assistant.log_sources import LogSource, log_sources, log_texts
from mrfoundry.assistant.shown_text import shown_text
from mrfoundry.assistant.text_context import Description, TextContext, fits_unit, label_object
from mrfoundry.assistant.text_numbers import (
    AnswerLanguage,
    NumberKind,
    TextNumber,
    names_with_digits,
    read_numbers,
)
from mrfoundry.assistant.text_units import DIMENSIONLESS, unit_exponents
from mrfoundry.core.units import CELSIUS_ZERO_K, LENGTH_ZERO_BELOW_M

__all__ = [
    "MAX_TEXT_LENGTH",
    "MIN_SIGNIFICANT_DIGITS",
    "AnswerCheck",
    "CheckedNumber",
    "Reason",
    "Verdict",
    "check_answer",
]

MIN_SIGNIFICANT_DIGITS: Final = 2
"""Digits a rounded number must show. With one digit, "2 mm" would stand for every value from
1.5 mm to 2.5 mm. A choice of this check, not a physical constant."""

_FLOAT_RTOL: Final = Fraction(1, 10**12)
"""Relative tolerance for the rounding of floats in the log, far below any digit shown."""

MAX_TEXT_LENGTH: Final = 10_000
"""Characters of an answer or a question. The bound keeps the time of the check short."""


class Verdict(StrEnum):
    """What the check says about one number."""

    SOURCED = "sourced"
    """It is a result in the call log."""
    ENTERED = "entered"
    """The engineer entered it in the application; the call log repeats it."""
    GIVEN_BY_USER = "given_by_user"
    NOT_A_RESULT = "not_a_result"
    """A list number, a date, a name, or the number of a part in the log or in the question."""
    REJECTED = "rejected"
    """It has no source."""


class Reason(StrEnum):
    """Why a number or an answer is rejected."""

    NO_SOURCE = "no_source"
    UNREADABLE = "unreadable"
    DERIVED = "derived"
    """A comparison the model made itself: "twice", "15 % more"."""
    MISSING_UNIT = "missing_unit"
    WRONG_UNIT = "wrong_unit"
    MODEL_INPUT = "model_input"
    """An argument the model chose for a call, not given by the user."""
    TOO_FEW_DIGITS = "too_few_digits"
    CROSSES_LIMIT = "crosses_limit"
    WRONG_COMPARISON = "wrong_comparison"
    WRONG_QUANTITY = "wrong_quantity"
    WRONG_PART = "wrong_part"
    UNNAMED = "unnamed"
    """The text does not say what the number is."""
    AMBIGUOUS = "ambiguous"
    """Other values in the log fit the same words."""
    UNKNOWN_WORDS = "unknown_words"
    """A word next to the number is in no word list, so it could change the meaning."""
    NOT_CALCULATED = "not_calculated"
    """The engineer entered the number, but the text calls it calculated."""
    UNKNOWN_PART = "unknown_part"
    WARNING_NOT_NAMED = "warning_not_named"
    TOO_LONG = "too_long"
    """The answer is longer than :data:`MAX_TEXT_LENGTH`; its numbers were not read."""


_REASON_TEXTS: Final = {
    Reason.NO_SOURCE: "no result in the call log has this value and unit",
    Reason.UNREADABLE: "the number cannot be read",
    Reason.DERIVED: "a comparison that no tool returned",
    Reason.MISSING_UNIT: "the number has no unit, but the logged value has one",
    Reason.WRONG_UNIT: "the unit does not fit the logged value",
    Reason.MODEL_INPUT: "an input of a call that the user did not give, not a result",
    Reason.TOO_FEW_DIGITS: "a rounded number needs at least two significant digits",
    Reason.CROSSES_LIMIT: "the rounding moves the value onto or across a limit of the result",
    Reason.WRONG_COMPARISON: "the logged value is not on the side of the number that the text says",
    Reason.WRONG_QUANTITY: "the logged value is another quantity than the text says",
    Reason.WRONG_PART: "the logged value belongs to another part than the text says",
    Reason.UNNAMED: "the text does not say which quantity this is",
    Reason.AMBIGUOUS: "other values in the call log fit the same words; name the part and the kind",
    Reason.UNKNOWN_WORDS: "the meaning of a word next to the number is not known",
    Reason.NOT_CALCULATED: "the engineer entered this value; no tool calculated it",
    Reason.UNKNOWN_PART: "no part with this number is in the call log or in the question",
    Reason.TOO_LONG: "the answer is too long to be checked",
    Reason.WARNING_NOT_NAMED: "a result has a warning that the answer does not mention",
}


@dataclass(frozen=True, slots=True)
class CheckedNumber:
    """One number of the answer."""

    text: str
    start: int
    end: int
    """Place in the answer: ``answer[start:end] == text``."""
    kind: NumberKind
    verdict: Verdict
    sources: tuple[LogSource, ...] = ()
    """The entries of the log it can come from; empty when it has no source there."""
    name_confirmed: bool = False
    """The sentence names the quantity of the source. ``False`` means "not checked"."""
    reason: Reason | None = None
    detail: str = ""


@dataclass(frozen=True, slots=True)
class AnswerCheck:
    """The result of :func:`check_answer`."""

    numbers: tuple[CheckedNumber, ...]
    """Every number of the answer, in the order of the text."""
    answer_reasons: tuple[Reason, ...] = ()
    """Reasons that concern the whole answer."""

    @property
    def rejected_numbers(self) -> tuple[CheckedNumber, ...]:
        """The numbers without a source."""
        return tuple(n for n in self.numbers if n.verdict is Verdict.REJECTED)

    @property
    def is_accepted(self) -> bool:
        """Whether the answer may be shown."""
        return not self.rejected_numbers and not self.answer_reasons

    def explanation(self) -> str:
        """Return one line per reason for the rejection, empty for an accepted answer."""
        lines = [
            f"{number.text!r} at {number.start}: {number.detail}"
            for number in self.rejected_numbers
        ]
        return "\n".join([*lines, *(_REASON_TEXTS[reason] for reason in self.answer_reasons)])


# ---------------------------------------------------------------------------
# Value, rounding and limits
# ---------------------------------------------------------------------------

_KELVIN: Final = (("K", Fraction(1)),)


def _close(first: Fraction, second: Fraction) -> bool:
    return abs(first - second) <= _FLOAT_RTOL * max(abs(first), abs(second))


def _is_difference(source: LogSource) -> bool:
    return "superheat" in source.kinds


def _in_text_unit(value: float, source: LogSource, number: TextNumber) -> Fraction:
    """Return a value of the log in the unit of the text."""
    if number.unit is None:
        return Fraction(value)
    exact = Fraction(value) * number.unit.per_si
    if number.unit.is_celsius and not _is_difference(source):
        return exact - Fraction(str(CELSIUS_ZERO_K))
    return exact


def _has_value(number: TextNumber, value: Fraction) -> bool:
    """Whether ``number`` shows ``value``, rounded to its digits."""
    assert number.value is not None
    distance = abs(value - number.value)
    return distance <= number.half_step + _FLOAT_RTOL * max(abs(value), abs(number.value))


def _side(value: Fraction, limit: Fraction) -> int:
    return 0 if _close(value, limit) else (1 if value > limit else -1)


def _limit_problem(number: TextNumber, source: LogSource, value: Fraction) -> Reason | None:
    """Return the reason when ``number`` is too coarse for ``value`` or crosses a limit."""
    assert number.value is not None
    if _close(value, number.value):
        return None
    if source.unit == "m" and number.value == 0 and abs(source.value) < LENGTH_ZERO_BELOW_M:
        return None  # a float residue of zero
    limits = [_in_text_unit(limit, source, number) for limit in source.limits]
    for limit in (Fraction(0), *limits):
        side = _side(value, limit)
        if side and _side(number.value, limit) != side:
            return Reason.CROSSES_LIMIT
    if number.significant_digits < MIN_SIGNIFICANT_DIGITS:
        return Reason.TOO_FEW_DIGITS
    return None


# ---------------------------------------------------------------------------
# The words around a number
# ---------------------------------------------------------------------------

_WARNING_RE: Final = any_of("warning")
_NEGATION_RE: Final = any_of("negation")
_BUT_RE: Final = any_of("but")
_SENTENCE_RE: Final = re.compile(r"(?:[^\n.;!?]|[.](?! |\n|$))+")
_WHOLE: Final = frozenset({"casting", "mold", "analysis"})
"""Parts that stand for the whole: "the pour time of the casting"."""
_EXTREMES: Final = {"maximum": max, "minimum": min}


def _same_kind(named: frozenset[str], kinds: frozenset[str]) -> bool:
    if any(kind in kinds for kind in named):
        return True
    return any(kinds & GENERIC_KINDS[kind] for kind in named if kind in GENERIC_KINDS)


def _part_problem(said: Description, source: LogSource) -> bool:
    """Whether the text names another part than the one of ``source``."""
    named = {label_object(name) for name in said.objects}
    own = {label_object(name) for name in source.objects}
    if source.is_bound:
        return False  # a limit holds for all parts
    if own - _WHOLE:
        if named and not named & own:
            return True
    elif named - _WHOLE:
        return True
    for part in {name for name, _ in said.labels}:
        said_ids = {i for name, i in said.labels if name == part}
        own_ids = {i for name, i in source.labels or source.context if name == part}
        if not own_ids & said_ids:
            return True
    own_labels = source.labels | source.context
    own_parts = {name for name, _ in source.labels}
    return any(
        label not in own_labels and label[0] not in {name for name, _ in said.labels} - own_parts
        for label in said.other_labels
        if label[0] not in own
    )


@dataclass(frozen=True, slots=True)
class _Fit:
    source: LogSource
    problem: Reason | None
    is_named: bool = False


class _Checker:
    def __init__(
        self,
        context: TextContext,
        sources: Sequence[LogSource],
        questions: Sequence[TextContext],
        dates: Collection[str],
    ) -> None:
        self._context = context
        self._sources = [source for source in sources if not source.is_input]
        self._inputs = [source for source in sources if source.is_input]
        self._questions = questions
        self._part_kinds = {
            (part, kind)
            for source in self._sources
            for part in source.objects
            for kind in source.kinds
        }
        self._dates = dates
        self._accepted: list[tuple[TextNumber, LogSource]] = []
        self._asked = questions[-1].only_quantity() if questions else frozenset()
        self._asked_part = questions[-1].only_part() if questions else (frozenset(), frozenset())
        self._labels = {label for source in self._sources for label in source.labels} | {
            (label_object(number.object_name), int(number.value))
            for question in questions
            for number in question.numbers
            if number.object_name is not None and number.value is not None
        }

    def check(self, number: TextNumber) -> tuple[Verdict, _Fit | None, tuple[LogSource, ...]]:
        """Return the verdict, the best fit (with the reason of a rejection) and the sources."""
        match number.kind:
            case NumberKind.LIST_MARKER | NumberKind.NAME:
                return Verdict.NOT_A_RESULT, None, ()
            case NumberKind.TEXT_LABEL:
                if self._context.names_quantity_before(number):
                    return _rejected(Reason.NO_SOURCE)  # "the margin is option 7"
                return Verdict.NOT_A_RESULT, None, ()
            case NumberKind.DATE:
                if self._context.text[number.start : number.end].lower() in self._dates:
                    return Verdict.NOT_A_RESULT, None, ()
                return _rejected(Reason.NO_SOURCE)
            case NumberKind.UNREADABLE:
                return _rejected(Reason.UNREADABLE)
            case NumberKind.RELATIVE:
                return _rejected(Reason.DERIVED)
            case NumberKind.LABEL:
                assert number.object_name is not None
                assert number.value is not None
                label = (label_object(number.object_name), int(number.value))
                if label in self._labels:
                    return Verdict.NOT_A_RESULT, None, ()
                return _rejected(Reason.UNKNOWN_PART)
        said = self._context.describe(number)
        if self._asked and not said.kinds and not said.objects:
            said = replace(said, objects=self._asked_part[0], labels=self._asked_part[1])
        fits = [
            self._fit(number, source, said)
            for source in self._sources
            if self._shows(number, source)
        ]
        if good := [fit for fit in fits if fit.problem is None]:
            good = [fit for fit in good if not fit.source.is_entered] or good
            confirmed = [fit for fit in good if fit.is_named] or good
            verdict = Verdict.ENTERED if good[0].source.is_entered else Verdict.SOURCED
            self._accepted.append((number, confirmed[0].source))
            return verdict, confirmed[0], tuple(fit.source for fit in confirmed)
        if repeated := self._repeated(number):
            return Verdict.SOURCED, _Fit(repeated, None, is_named=True), (repeated,)
        if self._is_given_by_user(number, said) and not self._contradicts(number, said):
            return Verdict.GIVEN_BY_USER, None, ()
        if fits:
            order = list(Reason)
            best = min(fits, key=lambda fit: order.index(fit.problem or Reason.NO_SOURCE))
            return Verdict.REJECTED, best, ()
        return _rejected(self._reason_without_fit(number))

    def _shows(self, number: TextNumber, source: LogSource) -> bool:
        exponents = () if number.unit is None else number.unit.exponents
        if source.exponents != exponents:
            return False
        is_percent = number.unit is not None and number.unit.is_percent
        if source.is_count or (isinstance(source.value, int) and source.unit == "1"):
            return not is_percent and number.value == source.value
        return _has_value(number, _in_text_unit(source.value, source, number))

    def _fit(self, number: TextNumber, source: LogSource, said: Description) -> _Fit:
        value = _in_text_unit(source.value, source, number)
        if problem := _limit_problem(number, source, value):
            return _Fit(source, problem)
        kinds = self._kinds(number, said)
        if problem := self._name_problem(source, said, kinds):
            return _Fit(source, problem)
        if self._has_rival(number, source, said, kinds):
            return _Fit(source, Reason.AMBIGUOUS)
        if self._comparison_fails(number, source, value, said):
            return _Fit(source, Reason.WRONG_COMPARISON)
        if said.unknown_words:
            return _Fit(source, Reason.UNKNOWN_WORDS)
        if source.is_entered and said.is_called_calculated:
            return _Fit(source, Reason.NOT_CALCULATED)
        return _Fit(source, None, bool(said.kinds) or source.is_count)

    def _kinds(self, number: TextNumber, said: Description) -> frozenset[str]:
        """Return the kinds the text names, else the only one the unit or the question allows."""
        if said.kinds:
            return said.kinds
        if number.unit is not None and number.unit.is_celsius:
            return frozenset({"temperature"})
        exponents = () if number.unit is None else number.unit.exponents
        possible = [name for name, kind in KINDS.items() if unit_exponents(kind.unit) == exponents]
        if exponents and len(possible) == 1:
            return frozenset(possible)
        return frozenset(kind for kind in self._asked if fits_unit(kind, number))

    def _name_problem(
        self, source: LogSource, said: Description, kinds: frozenset[str]
    ) -> Reason | None:
        """Return the reason when the text does not name ``source``."""
        if source.is_count:
            return None if source.objects & said.counted else Reason.UNNAMED
        if source.kinds:
            if not kinds and not (source.is_bound and "limit" in said.marks):
                return Reason.UNNAMED
            if kinds and not _same_kind(kinds, source.kinds):
                return Reason.WRONG_QUANTITY
        elif kinds and source.exponents:
            return Reason.WRONG_QUANTITY
        elif not source.marks:
            return Reason.UNNAMED
        allowed = source.marks.union(*(IMPLIED_MARKS.get(m, ()) for m in source.marks))
        if "casting" in source.objects & said.objects and kinds & {"volume", "area"}:
            allowed |= {"total"}
        if source.is_bound and "limit" in said.marks:
            allowed |= {"minimum" if "min" in re.split(r"[_#]", source.path) else "maximum"}
        extra = said.marks - allowed - WEAK_MARKS
        if extra - _EXTREMES.keys():
            return Reason.WRONG_QUANTITY
        if any(not self._is_extreme(source, word) for word in extra):
            return Reason.WRONG_QUANTITY
        # The poured mass is a total; the word may be left out.
        implied = IMPLIED_MARKS["pour"] if "pour" in said.marks else frozenset()
        if source.marks - said.marks - OPTIONAL_MARKS - implied:
            return Reason.UNNAMED
        is_unrelated = said.is_part_carried and not any(
            (part, kind) in self._part_kinds for part in said.objects for kind in source.kinds
        )
        # "The riser is 180 mm high. The pour time is 12 s.": a riser has no pour time.
        if not is_unrelated and _part_problem(said, source):
            return Reason.WRONG_PART
        return None

    def _is_extreme(self, source: LogSource, word: str) -> bool:
        """Whether ``source`` is the largest or the smallest one of its list."""
        values = [s.value for s in self._sources if _is_sibling(s, source)]
        return len(values) > 1 and source.value == _EXTREMES[word](values)

    def _has_rival(
        self, number: TextNumber, source: LogSource, said: Description, kinds: frozenset[str]
    ) -> bool:
        """Whether the words fit another value that this list of numbers does not show."""
        chain = self._context.chain(number)
        missing = len(source.marks - said.marks)
        return any(
            self._name_problem(other, said, kinds) is None
            and len(other.marks - said.marks) <= missing
            and not _says_the_same(source, other)
            and not any(self._shows(shown, other) for shown in chain)
            for other in self._sources
            if other.exponents == source.exponents
            and other.value != source.value
            and other.is_count == source.is_count
            and not (other.is_bound and other.value == 0)  # the natural end of a range
        )

    def _comparison_fails(
        self, number: TextNumber, source: LogSource, value: Fraction, said: Description
    ) -> bool:
        """Whether "above" or "below" is wrong for the number before or for the value itself."""
        if not said.comparison:
            return False
        assert number.value is not None
        before = self._context.compared_with(number)
        if before is not None:
            assert before.value is not None
            first, second = _si(before), _si(number)
            return _side(first, second) != said.comparison
        if source.is_bound or _close(value, number.value):
            return False
        return _side(value, number.value) != said.comparison

    def _repeated(self, number: TextNumber) -> LogSource | None:
        """Return the source of ``120 mm`` in ``120 mm wide and 180 mm high (120 x 180 mm)``."""
        chain = self._context.chain(number)
        text, count = self._context.text, len(chain)
        before = self._accepted[-count - 1 :] if number is not chain[0] else self._accepted[-count:]
        shown = [item for item in before if item[0] not in chain][-count:]
        if count < 2 or len(shown) < count or text[chain[-1].end : chain[-1].end + 1] != ")":
            return None
        if not re.fullmatch(r"[^\d()\n.;]{0,30} \(", text[shown[-1][0].end : chain[0].start]):
            return None
        first, source = shown[chain.index(number)]
        is_same = first.unit is not None and number.unit is not None and _si(first) == _si(number)
        if is_same:
            self._accepted.append((number, source))
        return source if is_same else None

    def _is_given_by_user(self, number: TextNumber, said: Description) -> bool:
        return not said.unknown_words and any(
            _repeats(number, given) and _is_same_statement(said, question.describe(given), given)
            for question in self._questions
            for given in question.numbers
            if given.kind is NumberKind.VALUE
        )

    def _contradicts(self, number: TextNumber, said: Description) -> bool:
        """Whether the text calls a number of the user a result that the log has otherwise."""
        if said.is_called_given:
            return False
        exponents = () if number.unit is None else number.unit.exponents
        return said.is_called_calculated or any(
            source.exponents == exponents and self._name_problem(source, said, said.kinds) is None
            for source in self._sources
            if said.kinds and not source.is_bound and not source.is_count
        )

    def _reason_without_fit(self, number: TextNumber) -> Reason:
        """Return the most helpful reason; the number is rejected in any case."""
        if any(self._shows(number, source) for source in self._inputs):
            return Reason.MODEL_INPUT
        assert number.value is not None
        for source in self._sources:
            for power in _PREFIX_POWERS:
                if source.exponents and _has_value(
                    number, Fraction(source.value) * Fraction(10) ** power
                ):
                    return Reason.MISSING_UNIT if number.unit is None else Reason.WRONG_UNIT
        return Reason.NO_SOURCE


_PREFIX_POWERS: Final = (-3, 0, 2, 3, 4, 6, 9)
"""Powers of ten between SI units and mm, cm, their areas and volumes, and g or t."""


def _rejected(reason: Reason) -> tuple[Verdict, _Fit, tuple[LogSource, ...]]:
    return Verdict.REJECTED, _Fit(_NO_SOURCE, reason), ()


_NO_SOURCE: Final = LogSource("", "", "", 0, "1", (), "")


def _is_sibling(first: LogSource, second: LogSource) -> bool:
    """Whether two numbers are the same field of two items of one list."""

    def pattern(path: str) -> str:
        return re.sub(r"/\d+(?=/|$)", "/*", path)

    return first.call_id == second.call_id and pattern(first.path) == pattern(second.path)


def _repeats(number: TextNumber, given: TextNumber) -> bool:
    """Whether ``number`` is the number the user gave, maybe in another unit."""
    if number.value is None or given.value is None:
        return False
    if number.unit is None or given.unit is None:
        if number.unit is given.unit:
            return number.value == given.value
        units = [DIMENSIONLESS if n.unit is None else n.unit for n in (number, given)]
        if not any(unit.is_percent for unit in units):
            return False
        return _close(number.value / units[0].per_si, given.value / units[1].per_si)
    if number.unit.exponents != given.unit.exponents:
        return False
    if number.unit.is_celsius != given.unit.is_celsius:
        if number.unit.exponents != _KELVIN:
            return False
        kelvins = [
            n.value + (Fraction(str(CELSIUS_ZERO_K)) if n.unit and n.unit.is_celsius else 0)
            for n in (number, given)
            if n.value is not None
        ]
        return _close(kelvins[0], kelvins[1])
    if number.unit.is_percent != given.unit.is_percent:
        return _close(number.value / number.unit.per_si, given.value / given.unit.per_si)
    return _close(number.value * given.unit.per_si, given.value * number.unit.per_si)


def _is_same_statement(said: Description, asked: Description, given: TextNumber) -> bool:
    """Whether the answer uses a number of the user for what the user gave it for."""
    if said.is_called_given and not said.kinds:
        return True  # "your 72 mm part"
    if (said.marks ^ asked.marks) - WEAK_MARKS - OPTIONAL_MARKS:
        return False
    if said.objects - _WHOLE and not (
        said.objects & asked.objects and (said.labels == asked.labels or not said.labels)
    ):
        return False
    if given.unit is None or not given.unit.exponents:
        if said.kinds or asked.kinds:
            return bool(said.kinds & asked.kinds)
        return bool(said.noun) and said.noun == asked.noun
    if not said.kinds:
        return True
    if asked.kinds:
        return _same_kind(said.kinds, asked.kinds) or _same_kind(asked.kinds, said.kinds)
    return all(kind == "size" or kind in GENERIC_KINDS["size"] for kind in said.kinds) or (
        sum(fits_unit(kind, given) for kind in KINDS) == 1
    )


def _si(number: TextNumber) -> Fraction:
    """Return a value to compare with another one of the same unit system."""
    assert number.value is not None
    if number.unit is None:
        return number.value
    offset = Fraction(str(CELSIUS_ZERO_K)) if number.unit.is_celsius else Fraction(0)
    return number.value / number.unit.per_si + offset


def _says_the_same(first: LogSource, second: LogSource) -> bool:
    """Whether two tools returned the same quantity of the same part."""

    def words(source: LogSource) -> tuple[object, ...]:
        parts = source.objects - _WHOLE
        return source.kinds, parts, source.labels, source.marks - OPTIONAL_MARKS

    return first.tool_name != second.tool_name and words(first) == words(second)


def check_answer(
    answer: str,
    *,
    log: CallLog,
    language: AnswerLanguage,
    user_texts: Sequence[str] = (),
) -> AnswerCheck:
    """Check every number of ``answer`` against the call log (module docstring).

    Args:
        answer: The text for the user, with or without Markdown.
        log: The calls of the conversation.
        language: The language of the answer, which decides how ``1,234`` is read.
        user_texts: What the user wrote in this conversation, the oldest first. Of a text that is
            longer than :data:`MAX_TEXT_LENGTH` only the start is read.
    """
    if len(answer) > MAX_TEXT_LENGTH:
        return AnswerCheck((), (Reason.TOO_LONG,))
    questions = []
    names: set[str] = set()
    for text in user_texts:
        plain = shown_text(text[:MAX_TEXT_LENGTH]).text
        own_names = names_with_digits(plain)
        names |= own_names
        questions.append(
            TextContext(plain, read_numbers(plain, language=language, known_names=own_names))
        )
    known_texts = [question.text for question in questions]
    for text in log_texts(log):
        known_texts.append(shown_text(text).text)
        names |= names_with_digits(known_texts[-1])
    dates = {
        text[number.start : number.end].lower()
        for text in known_texts
        for number in read_numbers(text, language=language)
        if number.kind is NumberKind.DATE
    }
    shown = shown_text(answer)
    numbers = read_numbers(shown.text, language=language, known_names=names)
    context = TextContext(shown.text, numbers, language)
    checker = _Checker(context, log_sources(log), questions, dates)

    checked = []
    for number in numbers:
        verdict, fit, sources = checker.check(number)
        start, end = shown.source_span(number.start, number.end)
        reason = None if fit is None else fit.problem
        checked.append(
            CheckedNumber(
                answer[start:end],
                start,
                end,
                number.kind,
                verdict,
                sources,
                name_confirmed=fit is not None and fit.is_named,
                reason=reason,
                detail="" if reason is None else _detail(number, reason, context),
            )
        )
    return AnswerCheck(tuple(checked), _answer_reasons(shown.text, checked))


def _detail(number: TextNumber, reason: Reason, context: TextContext) -> str:
    text = number.problem or _REASON_TEXTS[reason]
    if reason is Reason.UNKNOWN_WORDS:
        text = f"{text}: {', '.join(context.describe(number).unknown_words)}"
    return text


def _answer_reasons(text: str, numbers: Sequence[CheckedNumber]) -> tuple[Reason, ...]:
    if not any(source.has_warning for number in numbers for source in number.sources):
        return ()
    told = False
    for sentence in _SENTENCE_RE.findall(text):
        denied = False
        for clause in _BUT_RE.split(sentence):
            rest, count = _WARNING_RE.subn(" ", clause)
            if count:
                denied = _NEGATION_RE.search(rest) is not None
                told = told or not denied
        if denied:
            return (Reason.WARNING_NOT_NAMED,)  # "there are no warnings"
    return () if told else (Reason.WARNING_NOT_NAMED,)
