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
5. **Name.** The words of the sentence do not contradict the entry: another quantity, another
   part of the casting, the number of another part, "required" for the available value, "largest"
   for one that is not. A number without a unit must be named by its sentence, because small
   numbers agree by chance.

An input of a call is no source, because the language model chose it. The same holds for its
copy in the output. A number the user gave is accepted when it is repeated exactly, in the same or
a converted unit, and is not called another quantity; it is marked :attr:`Verdict.GIVEN_BY_USER`.
A number that the engineer entered in the application follows the five rules and is marked
:attr:`Verdict.ENTERED`; it is rejected when the text before it calls it calculated.

An answer that uses a result with a warning must tell the reader about a warning.

What the check cannot find
--------------------------

* A right number in a wrong statement: a negation, a wrong conclusion or a wrong comparison of
  two right numbers.
* A mix-up of two quantities when the sentence names neither, or names them in words that are
  not in the word lists. :attr:`CheckedNumber.name_confirmed` is false for such a number.
* A mix-up of two parts when the answer names no part or gives it no number.
* Another warning than the one of the result.
* A wrong value that rounds to the same digits, or an invented one that is equal by chance to
  a logged value of the same unit in a sentence that does not name the quantity.
* Statements without numbers.
"""

import re
from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum
from fractions import Fraction
from typing import Final

from mrfoundry.assistant.call_log import CallLog
from mrfoundry.assistant.lexicon import LEXICONS, OBJECT_WORDS, any_of
from mrfoundry.assistant.lexicon_types import GENERIC_KINDS, KINDS
from mrfoundry.assistant.log_sources import LogSource, label_object, log_sources, log_texts
from mrfoundry.assistant.shown_text import shown_text
from mrfoundry.assistant.text_context import Binding, NamedQuantity, TextContext
from mrfoundry.assistant.text_numbers import (
    AnswerLanguage,
    NumberKind,
    TextNumber,
    names_with_digits,
    read_numbers,
)
from mrfoundry.assistant.text_units import unit_exponents
from mrfoundry.core.units import CELSIUS_ZERO_K, LENGTH_ZERO_BELOW_M

__all__ = [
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


class Verdict(StrEnum):
    """What the check says about one number."""

    SOURCED = "sourced"
    """It is a result in the call log."""
    ENTERED = "entered"
    """The engineer entered it in the application; the call log repeats it."""
    GIVEN_BY_USER = "given_by_user"
    NOT_A_RESULT = "not_a_result"
    """A list number, a date, a name or the number of a part that exists."""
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
    """A number without a unit whose sentence does not say what it is."""
    NOT_CALCULATED = "not_calculated"
    """The engineer entered the number, but the text calls it calculated."""
    UNKNOWN_PART = "unknown_part"
    WARNING_NOT_NAMED = "warning_not_named"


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
    Reason.UNNAMED: "the text does not say what this number without a unit is",
    Reason.NOT_CALCULATED: "the engineer entered this value; no tool calculated it",
    Reason.UNKNOWN_PART: "no part with this number is in the call log or in the question",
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


def _comparison_re(field: str) -> re.Pattern[str]:
    alternatives = "|".join(getattr(lexicon, field) for lexicon in LEXICONS.values())
    return re.compile(rf"(?<!\w)(?P<no>not |nie )?(?:{alternatives})(?: the| a| an)? ?$", re.I)


_BELOW_RE: Final = _comparison_re("below")
_ABOVE_RE: Final = _comparison_re("above")
_WARNING_RE: Final = any_of("warning")
_NO_WARNING_RE: Final = any_of("no_warning")
_CALCULATED_RE: Final = any_of("calculated")
_NUMBER_OF_RE: Final = re.compile(
    r"(?:number of|liczb\w+)(?: \w+)?(?: \w+)? ?(?:is|are|to|wynosi|:|=)? ?$", re.IGNORECASE
)
_COUNTED_RE: Final = re.compile(r"[ -](?:[^\W\d]+[ -]){0,2}?")


def _same_kind(named: frozenset[str], kinds: frozenset[str]) -> bool:
    if any(kind in kinds for kind in named):
        return True
    return any(not kinds or kinds & GENERIC_KINDS[kind] for kind in named if kind in GENERIC_KINDS)


def _same_part(named: frozenset[str], objects: frozenset[str]) -> bool:
    return bool({label_object(n) for n in named} & {label_object(o) for o in objects})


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
    ) -> None:
        self._context = context
        self._text = context.text
        self._sources = [source for source in sources if not source.is_input]
        self._inputs = [source for source in sources if source.is_input]
        self._questions = questions
        self._asked = questions[-1].only_quantity() if questions else frozenset()
        self._labels = {label for source in self._sources for label in source.labels} | {
            (label_object(number.object_name), int(number.value))
            for question in questions
            for number in question.numbers
            if number.object_name is not None and number.value is not None
        }

    def check(self, number: TextNumber) -> tuple[Verdict, _Fit | None, tuple[LogSource, ...]]:
        """Return the verdict, the best fit (with the reason of a rejection) and the sources."""
        match number.kind:
            case NumberKind.LIST_MARKER | NumberKind.DATE | NumberKind.TEXT_LABEL | NumberKind.NAME:
                return Verdict.NOT_A_RESULT, None, ()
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
        named = self._context.quantity(number)
        fits = [
            self._fit(number, source, named)
            for source in self._sources
            if self._is_candidate(number, source)
        ]
        if good := [fit for fit in fits if fit.problem is None]:
            good = [fit for fit in good if not fit.source.is_entered] or good
            confirmed = [fit for fit in good if fit.is_named] or good
            verdict = Verdict.ENTERED if good[0].source.is_entered else Verdict.SOURCED
            return verdict, confirmed[0], tuple(fit.source for fit in confirmed)
        if self._is_given_by_user(number, named):
            return Verdict.GIVEN_BY_USER, None, ()
        if fits:
            order = list(Reason)
            best = min(fits, key=lambda fit: order.index(fit.problem or Reason.NO_SOURCE))
            return Verdict.REJECTED, best, ()
        return _rejected(self._reason_without_fit(number))

    def _is_candidate(self, number: TextNumber, source: LogSource) -> bool:
        exponents = () if number.unit is None else number.unit.exponents
        if source.exponents != exponents:
            return False
        is_percent = number.unit is not None and number.unit.is_percent
        if source.is_count or (isinstance(source.value, int) and source.unit == "1"):
            return not is_percent and number.value == source.value
        return _has_value(number, _in_text_unit(source.value, source, number))

    def _fit(self, number: TextNumber, source: LogSource, named: NamedQuantity) -> _Fit:
        value = _in_text_unit(source.value, source, number)
        problem = _limit_problem(number, source, value) or self._comparison_problem(
            number, source, value
        )
        if problem is not None:
            return _Fit(source, problem)
        kinds = named.kinds or self._asked_kinds(number)
        if kinds and not source.is_count and not _same_kind(kinds, source.kinds):
            return _Fit(source, Reason.WRONG_QUANTITY)
        if not self._qualifiers_fit(number, source, named):
            return _Fit(source, Reason.WRONG_QUANTITY)
        if not self._part_fits(number, source, named):
            return _Fit(source, Reason.WRONG_PART)
        is_named = (
            bool(named.kinds) and _same_kind(named.kinds, source.kinds) and bool(source.kinds)
        )
        if not source.exponents:
            if source.is_count or not source.kinds:
                is_named = self._is_counted(number, source) or self._names_key(number, source)
            else:
                is_named = is_named or self._names_key(number, source)
            if not is_named:
                return _Fit(source, Reason.UNNAMED)
        if source.is_entered and self._is_called_calculated(number):
            return _Fit(source, Reason.NOT_CALCULATED)
        return _Fit(source, None, is_named)

    def _asked_kinds(self, number: TextNumber) -> frozenset[str]:
        """Return the kind the user asked for when it has the unit of ``number``."""
        exponents = () if number.unit is None else number.unit.exponents
        return frozenset(
            kind for kind in self._asked if unit_exponents(KINDS[kind].unit) == exponents
        )

    def _comparison_problem(
        self, number: TextNumber, source: LogSource, value: Fraction
    ) -> Reason | None:
        assert number.value is not None
        if source.is_bound or _close(value, number.value):
            return None
        start, _ = self._context.sentence(number.start)
        before = self._text[start : number.start]
        for pattern, side in ((_BELOW_RE, -1), (_ABOVE_RE, 1)):
            found = pattern.search(before)
            if found is not None and found["no"] is None and _side(value, number.value) != side:
                return Reason.WRONG_COMPARISON
        return None

    def _qualifiers_fit(self, number: TextNumber, source: LogSource, named: NamedQuantity) -> bool:
        words = self._context.qualifiers(number, named)
        if "limit" in words and not source.is_bound:
            return False
        if source.is_bound and "limit" not in words and not self._speaks_of_limit(number):
            return False  # a limit is no value of the quantity: "the margin is 2"
        for first, second in _OPPOSITES:
            for word, other in ((first, second), (second, first)):
                if word in words and other in source.qualifiers and word not in source.qualifiers:
                    return False
        if "required" in words and self._has_twin(source, "required"):
            return False
        for word, choose in (("maximum", max), ("minimum", min)):
            values = [s.value for s in self._sources if _is_sibling(s, source)]
            if word in words and len(values) > 1 and source.value != choose(values):
                return False
        return True

    def _is_called_calculated(self, number: TextNumber) -> bool:
        """Whether such a word stands before the number, after the last other value."""
        start, _ = self._context.sentence(number.start)
        for other in self._context.numbers:
            if other.kind is NumberKind.VALUE and start < other.end <= number.start:
                start = other.end
        return _CALCULATED_RE.search(self._text, start, number.start) is not None

    def _speaks_of_limit(self, number: TextNumber) -> bool:
        """Whether the sentence names a limit, and no numbered part between it and the number."""
        start, end = self._context.sentence(number.start)
        for match in _LIMIT_WORDS_RE.finditer(self._text, start, end):
            first, last = sorted((match.start(), number.start))
            if not any(
                first < label.start < last
                for label in self._context.numbers
                if label.kind is NumberKind.LABEL
            ):
                return True
        return False

    def _has_twin(self, source: LogSource, qualifier: str) -> bool:
        """Whether the same call has the quantity with ``qualifier`` as another number."""
        return qualifier not in source.qualifiers and any(
            other.call_id == source.call_id
            and other.exponents == source.exponents
            and other.kinds == source.kinds
            and qualifier in other.qualifiers
            for other in self._sources
        )

    def _part_fits(self, number: TextNumber, source: LogSource, named: NamedQuantity) -> bool:
        objects, _ = self._context.objects(number, named)
        if objects and source.objects and not _same_part(objects, source.objects):
            return False
        if source.is_bound or (source.is_count and not source.labels):
            return True  # a limit holds for all parts, and a count is about all of them
        for label in self._context.labels(number):
            assert label.object_name is not None
            assert label.value is not None
            part = label_object(label.object_name)
            ids = {i for name, i in source.labels if name == part}
            if (
                ids
                and int(label.value) not in ids
                and not self._other_label_fits(number, part, ids)
            ):
                return False
            if not ids and any(
                name == part and other.kinds == source.kinds and other.exponents == source.exponents
                for other in self._sources
                for name, _ in other.labels
            ):
                return False
        return True

    def _other_label_fits(self, number: TextNumber, part: str, ids: set[int]) -> bool:
        """Whether another number of a group ("zones 1 and 2") fits."""
        labels = self._context.labels(number)
        return any(
            label.object_name is not None
            and label_object(label.object_name) == part
            and label.value is not None
            and int(label.value) in ids
            for label in labels
        )

    def _is_counted(self, number: TextNumber, source: LogSource) -> bool:
        """Whether the noun of a count names what ``source`` counts: ``2 hot spots``."""
        after = _COUNTED_RE.match(self._text, number.end)
        if after is not None:
            for word in OBJECT_WORDS:
                for match in word.pattern.finditer(self._text, number.end):
                    gap = self._text[number.end : match.start()]
                    if _COUNTED_RE.fullmatch(gap) and word.name in source.objects:
                        return True
                    break
        start, _ = self._context.sentence(number.start)
        if _NUMBER_OF_RE.search(self._text[start : number.start]):
            return any(
                word.name in source.objects
                and word.pattern.search(self._text, start, number.start) is not None
                for word in OBJECT_WORDS
            )
        return False

    def _names_key(self, number: TextNumber, source: LogSource) -> bool:
        """Whether the sentence holds the key of ``source`` in words: ``feed efficiency``."""
        start, _ = self._context.sentence(number.start)
        words = source.name.removesuffix("_count").replace("_", " ")
        if len(words) < _MIN_KEY_LENGTH:
            return False
        before = self._text[start : number.start].lower()
        after = self._text[number.end :].lower().lstrip(" -")
        nearest = self._context.quantity(number)
        return after.startswith(words) or (words in before and nearest.binding is not Binding.TIGHT)

    def _is_given_by_user(self, number: TextNumber, named: NamedQuantity) -> bool:
        kinds = named.kinds if named.binding >= Binding.BEFORE else frozenset()
        return any(
            _repeats(number, given) and _fits_question(kinds, question.quantity(given), given)
            for question in self._questions
            for given in question.numbers
            if given.kind is NumberKind.VALUE
        )

    def _reason_without_fit(self, number: TextNumber) -> Reason:
        """Return the most helpful reason; the number is rejected in any case."""
        if any(self._is_candidate(number, source) for source in self._inputs):
            return Reason.MODEL_INPUT
        assert number.value is not None
        for source in self._sources:
            for power in _PREFIX_POWERS:
                if source.exponents and _has_value(
                    number, Fraction(source.value) * Fraction(10) ** power
                ):
                    return Reason.MISSING_UNIT if number.unit is None else Reason.WRONG_UNIT
        return Reason.NO_SOURCE


_MIN_KEY_LENGTH: Final = 4
_PREFIX_POWERS: Final = (-3, 0, 2, 3, 4, 6, 9)
"""Powers of ten between SI units and mm, cm, their areas and volumes, and g or t."""
_OPPOSITES: Final = (("required", "available"), ("top", "bottom"), ("minimum", "maximum"))
_LIMIT_WORDS_RE: Final = re.compile(
    "|".join(
        rf"(?<!\w)(?:{lexicon.qualifiers[name]})(?!\w)"
        for lexicon in LEXICONS.values()
        for name in ("limit", "minimum", "maximum")
    )
    + r"|range|zakres|outside|valid|ważn|between|między|poza",
    re.IGNORECASE,
)


def _rejected(reason: Reason) -> tuple[Verdict, _Fit, tuple[LogSource, ...]]:
    return Verdict.REJECTED, _Fit(_NO_SOURCE, reason), ()


_NO_SOURCE: Final = LogSource("", "", 0, "1", (), "")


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
        return number.unit is given.unit and number.value == given.value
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


def _fits_question(kinds: frozenset[str], question: NamedQuantity, given: TextNumber) -> bool:
    """Whether the answer calls a number of the user what the user called it."""
    if not kinds:
        return True
    asked = question.kinds if question.binding >= Binding.BEFORE else frozenset()
    if asked:
        named = kinds | {k for kind in kinds for k in GENERIC_KINDS.get(kind, ())}
        meant = asked | {k for kind in asked for k in GENERIC_KINDS.get(kind, ())}
        return bool(named & meant)
    if kinds & {"size", *GENERIC_KINDS["size"]}:
        return True
    exponents = () if given.unit is None else given.unit.exponents
    same_unit = [name for name, kind in KINDS.items() if unit_exponents(kind.unit) == exponents]
    return bool(exponents) and len(same_unit) == 1 and same_unit[0] in kinds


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
        user_texts: What the user wrote in this conversation, the oldest first.
    """
    questions = []
    names: set[str] = set()
    for text in user_texts:
        plain = shown_text(text).text
        own_names = names_with_digits(plain)
        names |= own_names
        questions.append(
            TextContext(plain, read_numbers(plain, language=language, known_names=own_names))
        )
    for text in log_texts(log):
        names |= names_with_digits(shown_text(text).text)
    shown = shown_text(answer)
    numbers = read_numbers(shown.text, language=language, known_names=names)
    checker = _Checker(TextContext(shown.text, numbers), log_sources(log), questions)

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
                detail="" if reason is None else number.problem or _REASON_TEXTS[reason],
            )
        )
    return AnswerCheck(tuple(checked), _answer_reasons(shown.text, checked))


def _answer_reasons(text: str, numbers: Sequence[CheckedNumber]) -> tuple[Reason, ...]:
    if not any(source.has_warning for number in numbers for source in number.sources):
        return ()
    denied = _NO_WARNING_RE.search(text) is not None
    if denied or _WARNING_RE.search(text) is None:
        return (Reason.WARNING_NOT_NAMED,)
    return ()
