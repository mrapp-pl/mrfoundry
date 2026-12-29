"""Source keys of caller-supplied parameters (rules 4 and 11 in AGENTS.md).

A rule that takes a literature number as a parameter (a safety margin, an efficiency, a
shrinkage) does not know where the number comes from. The caller passes the BibTeX keys of
its sources next to it, and the rule copies them into the ``source_keys`` of its
:class:`~mrfoundry.core.validity.Result`. A parameter given with no key is used, but the
result carries a ``missing_source`` warning: it is a low-confidence result until a human
names the source (the M1 "low confidence" label of the plan).

The rules cannot check that a key exists in ``docs/theory/refs.bib``: that would be I/O
(rule 5). The caller that loads the numbers checks it, as ``tools/check_constants.py`` does
for ``data/constants/``. Here a key only has to look like a BibTeX key. A key that only stands for
"no source", such as ``TODO`` or ``unknown``, counts as no key
(:func:`~mrfoundry.core.constants.is_placeholder_key`).
"""

import math
import re
import unicodedata
from collections.abc import Iterable
from numbers import Rational, Real
from typing import Final

from mrfoundry.core.constants import BIBTEX_KEY_PATTERN, TODO_SOURCE, is_placeholder_key
from mrfoundry.core.limit_text import value_text
from mrfoundry.core.validity import RuleWarning, WarningCode

__all__ = [
    "SourceKeys",
    "check_finite",
    "check_source_keys",
    "missing_source_warning",
    "without_placeholder_keys",
]

SourceKeys = tuple[str, ...]
"""BibTeX keys (entries of ``docs/theory/refs.bib``) that a parameter is taken from."""

_KEY_RE: Final = re.compile(BIBTEX_KEY_PATTERN)

_REFUSED_CATEGORIES: Final = frozenset({"Cc", "Cf", "Cs"})
"""Unicode categories that no source key may contain, though ``BIBTEX_KEY_PATTERN`` lets them
through: control characters (a terminal acts on them), format characters (invisible, or they
reorder the text around them) and lone surrogates (not valid text, so a
:class:`~mrfoundry.core.validity.Result` cannot hold them)."""

# A binary sequence iterates as integers (b"ab" as 97 and 98) and an empty one would pass
# as no keys, so it is rejected by its type like a string is. The gating rules share this
# one definition for their sequence inputs (mrfoundry.rules.gating imports it from here).
_BINARY_TYPES: Final = (bytes, bytearray, memoryview)


def check_source_keys(source_keys: Iterable[str], *, parameter: str) -> SourceKeys:
    """Validate the source keys of ``parameter`` and return them without duplicates.

    An empty iterable is allowed: it means the parameter has no source yet. Any iterable of
    keys (a tuple, a list, an iterator, a generator) is read once into a tuple before the
    keys are validated, as the sequence inputs of the gating rules are, so a one-shot
    iterator gives the same keys as a list. The keys keep the order in which
    ``source_keys`` yields them (the first of two duplicates stays), so an unordered
    ``set`` gives them in an order that can change between runs: pass a tuple or a list.
    A key that only stands for "no source" (``TODO``, ``unknown``, ``?``) is left out, so a
    parameter with nothing else gets the ``missing_source`` warning.

    Raises:
        TypeError: if ``source_keys`` is a single string instead of an iterable of keys,
            or a binary sequence (``bytes``, ``bytearray`` or ``memoryview``), even an
            empty one. A string is an ``Iterable[str]`` to a type checker, so the
            signature accepts it, but it is rejected at runtime because it would be read
            as one-letter keys.
        ValueError: if a key is not a valid BibTeX key, e.g. blank, with a space, with a
            control character, an invisible format character or a lone surrogate, or the
            ``TODO(source)`` placeholder (pass no key instead). The message shows the key
            with ``repr``, which escapes those characters, so it is safe to print.
    """
    if isinstance(source_keys, str):
        raise TypeError(f"source keys of {parameter} must be a tuple of keys, not a string")
    if isinstance(source_keys, _BINARY_TYPES):
        raise TypeError(
            f"source keys of {parameter} must be a tuple of keys, not {type(source_keys).__name__}"
        )
    # Materialized once: validating a one-shot iterator would otherwise consume it, and
    # its keys would be lost before they are returned.
    keys = tuple(source_keys)
    for key in keys:
        if not isinstance(key, str):
            raise TypeError(f"source key {key!r} of {parameter} is not a string")
        if TODO_SOURCE in key:
            raise ValueError(
                f"source key {key!r} of {parameter}: pass no key instead of {TODO_SOURCE}"
            )
        if _KEY_RE.fullmatch(key) is None or _has_refused_character(key):
            raise ValueError(f"source key {key!r} of {parameter} is not a valid BibTeX key")
    return tuple(dict.fromkeys(without_placeholder_keys(keys)))


def without_placeholder_keys(source_keys: Iterable[str]) -> SourceKeys:
    """``source_keys`` without those that only stand for "no source" (``TODO``, ``unknown``, ``?``).

    For inputs that are shown or stored next to a result, so that both name the same sources. The
    keys are not checked otherwise: one that is no BibTeX key, such as ``TODO(source)``, stays, and
    :func:`check_source_keys` refuses it.
    """
    return tuple(
        key
        for key in source_keys
        if not isinstance(key, str)
        or _KEY_RE.fullmatch(key) is None
        or _has_refused_character(key)
        or not is_placeholder_key(key)
    )


def _has_refused_character(key: str) -> bool:
    """Whether ``key`` has a character of one of the ``_REFUSED_CATEGORIES``."""
    return any(unicodedata.category(char) in _REFUSED_CATEGORIES for char in key)


def missing_source_warning(*, quantity: str, value: float) -> RuleWarning:
    """Return the ``missing_source`` warning for a parameter given without a source key."""
    return RuleWarning(
        code=WarningCode.MISSING_SOURCE,
        quantity=quantity,
        value=value,
        message=(
            f"{quantity} = {value_text(value)} was given without a source ({TODO_SOURCE}); "
            "the result has low confidence"
        ),
    )


def check_finite(value: float, *, name: str) -> float:
    """Return ``value`` as a Python float, or raise when it is not a finite number.

    A number is a real number as mrf-core takes it in ``Result`` and ``ValidityRange``:
    any :class:`numbers.Real` (an int, a float, a NumPy scalar such as ``numpy.float32``
    or ``numpy.int64``, a ``fractions.Fraction``) except a bool. It is converted with
    ``float()``, so a rule computes with Python floats and its result holds no NumPy
    scalar; a float input comes back as the same float, bit for bit.

    A type with more range than a float (a fraction, ``numpy.longdouble``) can hold a
    nonzero number that ``float()`` rounds to zero. That silent underflow is rejected, never
    returned as a zero; a zero of any type is still a zero.

    Raises:
        TypeError: if ``value`` is a bool (Python's or NumPy's) or not a real number,
            e.g. a string, a ``decimal.Decimal`` or a complex number, or a
            :class:`numbers.Real` that ``float()`` refuses, such as a ``numpy.timedelta64``
            with a unit.
        ValueError: if ``value`` is NaN or infinite, a number too large for a float, or a
            nonzero number so small that it rounds to zero. The message shows the value,
            except for an int (or a fraction) with more digits than
            ``sys.get_int_max_str_digits()``, which is described instead.
    """
    # numpy.bool is not a numbers.Real, so only Python's bool, an int, is excluded by name.
    if isinstance(value, bool) or not isinstance(value, Real):
        raise TypeError(f"{name} must be a number, got {type(value).__name__}")
    try:
        number = float(value)
    except OverflowError:
        raise ValueError(f"{name} = {_shown(value)} is not a finite number") from None
    except TypeError:
        raise TypeError(f"{name} must be a number, got {type(value).__name__}") from None
    if not math.isfinite(number):
        raise ValueError(f"{name} = {_shown(value)} is not a finite number")
    # float() returns a float input unchanged, so this only catches a wider type's underflow.
    if number == 0.0 and value != 0:
        raise ValueError(f"{name} = {_shown(value)} is too small for a float: it rounds to zero")
    return number


def _shown(value: float) -> str:
    """``value`` as the error messages of :func:`check_finite` and the rules show it.

    An int or a float (a subclass included) is shown as ``f"{value}"``, as it always was.
    Any other number is shown as ``str(value)``, the value as given: a NumPy scalar formats
    as the float it converts to, so ``f"{value}"`` would show ``numpy.longdouble("1e-4000")``
    as ``0.0``, ``numpy.longdouble("1e4000")`` as ``inf`` and ``numpy.float32(-0.1)`` as
    ``-0.10000000149011612``. An int with more digits than ``sys.get_int_max_str_digits()``
    cannot be turned into text (a ``ValueError``), so such an int, or a fraction made of
    one, is described instead.
    """
    try:
        return f"{value}" if isinstance(value, int | float) else str(value)
    except ValueError:
        if isinstance(value, int):
            return "an int too large to show"
        if isinstance(value, Rational):  # e.g. a Fraction with such an int in it
            return f"a {type(value).__name__} too large to show"
        raise
