"""Validity ranges, rule warnings and results that carry them (rule 11 in AGENTS.md).

A value computed outside the range where its rule or constant is valid is never returned
silently: it comes back inside a :class:`Result` together with a :class:`RuleWarning`.
:func:`is_normal_positive` is the shared check that a positive input or computed value is
a finite, normal float and not a subnormal one that has lost precision.

JSON
----

:class:`ValidityRange`, :class:`RuleWarning` and :class:`Result` write a non-finite float
in ``model_dump_json`` as the JSON strings ``"Infinity"``, ``"-Infinity"`` and ``"NaN"``
(pydantic's ``ser_json_inf_nan="strings"``), and ``model_validate_json`` reads them back as
the same floats. The default would write ``null``, which loses the value of a NaN warning
and cannot be read back as an open range side (``-inf`` or ``inf``). Strings keep the
output strict JSON (RFC 8259), which has no ``NaN`` or ``Infinity`` literals: the project
reader in ``mrf-project`` rejects those literals as a damaged file, and so do strict
parsers such as ``JSON.parse``. A range bound must otherwise be a number, so
:class:`ValidityRange` accepts the strings ``"Infinity"`` and ``"-Infinity"`` only in
``model_validate_json`` (a ``"NaN"`` bound is rejected as NaN).

The setting covers the fields of these three models, so a ``Result`` whose value is a
float or a tuple of floats round-trips. A value that is another pydantic model (e.g.
``Result[GatingAreas]``), and a model that embeds these types, keep their own config: a
non-finite float in their own fields is still written as ``null``.
``model_dump(mode="json")`` is not affected: it keeps the floats.
"""

from __future__ import annotations

import math
import sys
import types
from collections.abc import Iterable, Mapping
from enum import StrEnum
from numbers import Real
from typing import Annotated, Any, Final, Self, Union, get_args, get_origin

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    ValidationInfo,
    field_validator,
    model_validator,
)

from mrfoundry.core.limit_text import value_text
from mrfoundry.core.units import is_si_unit

__all__ = [
    "Result",
    "RuleWarning",
    "ValidityRange",
    "WarningCode",
    "check_range",
    "is_normal_positive",
]


_DIMENSIONLESS_UNIT = "1"
"""SI unit of a dimensionless quantity; messages leave it out after a number."""

_SOURCE_KEY_PATTERN: Final = r"^[^\s,{}()]+$"
"""A source key: a BibTeX key or a profile source key (ADR 0017), with no blanks, commas,
braces or parentheses, so ``TODO(source)`` is never a key. It repeats
:data:`mrfoundry.core.constants.BIBTEX_KEY_PATTERN`, which this module cannot import
(``constants`` imports ``validity``); a test keeps the two equal."""

_SourceKey = Annotated[str, Field(pattern=_SOURCE_KEY_PATTERN)]

_MODEL_CONFIG: Final = ConfigDict(frozen=True, extra="forbid", ser_json_inf_nan="strings")
"""Immutable, no unknown fields, and a JSON round trip that keeps NaN and infinities
(module docstring, "JSON")."""

_JSON_NON_FINITE_STRINGS: Final = frozenset({"Infinity", "-Infinity", "NaN"})
"""How ``ser_json_inf_nan="strings"`` writes a non-finite float in ``model_dump_json``."""


def _require_number(value: object, *, what: str, info: ValidationInfo) -> object:
    """Return ``value`` if it is a real number, else raise ``ValueError``.

    A real number is an int, a float or a NumPy scalar. ``numbers.Real`` covers them, but
    neither str nor bytes (nor ``decimal.Decimal``); bool is an int, so it is excluded by
    name. In JSON input a non-finite float arrives as the string ``model_dump_json`` writes
    (module docstring, "JSON"), and only that string passes.
    """
    if info.mode == "json" and isinstance(value, str) and value in _JSON_NON_FINITE_STRINGS:
        return value
    if isinstance(value, bool) or not isinstance(value, Real):
        raise ValueError(f"{what} must be a number, not {value!r}")
    return value


def _require_float_items(value: object, annotation: object, info: ValidationInfo) -> object:
    """Apply :func:`_require_number` to the parts of ``value`` that ``annotation`` types
    as a float, and return ``value`` for pydantic to validate.

    A float part is the value itself for ``float``, each item for a tuple of floats
    (``tuple[float, ...]`` or ``tuple[float, float]``), and the same inside ``X | None``
    and nested tuples. For a tuple type, any iterable that pydantic would accept (a list,
    a set, a deque, a generator, a NumPy array) is turned into a tuple first and returned,
    so pydantic validates the very items checked here and a generator is read only once.
    A str, bytes or a mapping is not split into items; pydantic rejects it. Other types
    (e.g. ``list[float]`` or ``float | int``) are left to pydantic.
    """
    if annotation is float:
        return _require_number(value, what="a result value", info=info)
    origin = get_origin(annotation)
    args = get_args(annotation)
    if origin in (Union, types.UnionType):
        others = [arg for arg in args if arg is not type(None)]
        if value is not None and len(others) == 1:
            return _require_float_items(value, others[0], info)
        return value
    if origin is not tuple or isinstance(value, str | bytes | bytearray | Mapping):
        return value
    if not isinstance(value, Iterable):
        return value
    try:
        items = tuple(value)
    except TypeError:  # e.g. a 0-d NumPy array: pydantic's error
        return value
    if args[1:] == (Ellipsis,):  # tuple[X, ...]
        item_types: tuple[object, ...] = (args[0],) * len(items)
    elif len(args) == len(items):
        item_types = args
    else:
        return items  # a wrong length is pydantic's error
    return tuple(
        _require_float_items(item, item_type, info)
        for item, item_type in zip(items, item_types, strict=True)
    )


class WarningCode(StrEnum):
    """Machine-readable kind of a :class:`RuleWarning`."""

    OUT_OF_RANGE = "out_of_range"
    """The value lies outside the validity range."""
    NON_FINITE = "non_finite"
    """The value is NaN or infinite."""
    MISSING_SOURCE = "missing_source"
    """The value depends on a constant whose source is still ``TODO(source)``."""
    LOW_CONFIDENCE = "low_confidence"
    """The value depends on data of low confidence or on a default value (ADR 0010)."""
    INGATE_VELOCITY_EXCEEDED = "ingate_velocity_exceeded"
    """The metal velocity at an ingate is above the velocity limit (ADR 0016)."""
    UNVERIFIED_THRESHOLD = "unverified_threshold"
    """The result uses a limit with no verified source for this alloy family (ADR 0016)."""
    NO_VELOCITY_REDUCER = "no_velocity_reducer"
    """A naturally pressurized gating system has no filter, vortex element or trap."""
    FILTER_FREE_FALL = "filter_free_fall"
    """A filter in a top-gated system, with the metal falling freely behind it."""
    FILTER_REQUIRES_SPRUE_CHOKE = "filter_requires_sprue_choke"
    """A filter in a gating system whose choke is not at the sprue bottom."""
    SERIES_RUNNER_SPLIT = "series_runner_split"
    """Several ingates on a one-side series runner: the calculated flow split may be optimistic."""


class ValidityRange(BaseModel):
    """Closed interval ``[min, max]`` in an SI unit where a rule or constant is valid.

    Use ``-inf`` or ``inf`` for an open side. A bound is a real number (an int, a float or
    a NumPy scalar) and is stored as a float; a bool or a string (e.g. TOML ``true`` or
    ``"0.5"``) is rejected, as ``Constant.value`` rejects them, and so is a
    ``decimal.Decimal``, which is not a :class:`numbers.Real`. The only exception is
    ``model_validate_json``, which reads the strings ``"Infinity"`` and ``"-Infinity"``
    that ``model_dump_json`` writes for an open side.
    """

    model_config = _MODEL_CONFIG

    min: float
    max: float
    unit: str = Field(min_length=1)

    @field_validator("min", "max", mode="before")
    @classmethod
    def _is_number(cls, bound: object, info: ValidationInfo) -> object:
        return _require_number(bound, what="a range bound", info=info)

    @field_validator("min", "max")
    @classmethod
    def _not_nan(cls, bound: float) -> float:
        if math.isnan(bound):
            raise ValueError("a range bound must not be NaN")
        return bound

    @field_validator("unit")
    @classmethod
    def _si_unit(cls, unit: str) -> str:
        if not is_si_unit(unit):
            raise ValueError(f"unit {unit!r} is not an SI unit (rule 1 in AGENTS.md)")
        return unit

    @model_validator(mode="after")
    def _ordered(self) -> Self:
        if self.min > self.max:
            raise ValueError(f"range min {self.min} is greater than max {self.max}")
        return self

    def contains(self, value: float) -> bool:
        """Return whether ``value`` lies inside the closed range. NaN is never inside."""
        return self.min <= value <= self.max

    def format_bounds(self) -> str:
        """Return the range for a message: ``"[min, max] unit"``, e.g. ``"[0.0, 1.0] m"``.

        The dimensionless unit ``"1"`` is left out, because it would read as a digit
        (``[1.0, inf] 1``). An open side prints as ``-inf`` or ``inf``.
        """
        return f"[{self.min}, {self.max}]{self.unit_suffix()}"

    def unit_suffix(self) -> str:
        """Return ``" unit"`` to write after a number in :attr:`unit`, or ``""`` for ``"1"``.

        Messages that print a value next to :meth:`format_bounds` use it, so the value
        and the range follow the same rule.
        """
        return "" if self.unit == _DIMENSIONLESS_UNIT else f" {self.unit}"

    def check(self, value: float, *, quantity: str) -> RuleWarning | None:
        """Return a warning when ``value`` (in :attr:`unit`) is outside the range, else ``None``.

        The message names the unit after each number, except the dimensionless unit
        ``"1"``, which would read as a digit (``0.9 1``); the range is written by
        :meth:`format_bounds`.

        Args:
            value: value to check, in :attr:`unit`.
            quantity: name of the checked quantity for the message, e.g. ``"modulus_m"``.
        """
        suffix = self.unit_suffix()
        if not math.isfinite(value):
            return RuleWarning(
                code=WarningCode.NON_FINITE,
                quantity=quantity,
                value=value,
                valid_range=self,
                message=f"{quantity} = {value}{suffix} is not a finite number",
            )
        if self.contains(value):
            return None
        return RuleWarning(
            code=WarningCode.OUT_OF_RANGE,
            quantity=quantity,
            value=value,
            valid_range=self,
            message=(
                f"{quantity} = {value_text(value, self.min, self.max)}{suffix} is outside the "
                f"validity range {self.format_bounds()}"
            ),
        )


class RuleWarning(BaseModel):
    """A warning attached to a result, e.g. a value outside its validity range."""

    model_config = _MODEL_CONFIG

    code: WarningCode
    message: str = Field(min_length=1)
    quantity: str = Field(min_length=1)
    value: float | None = None
    valid_range: ValidityRange | None = None


class Result[T](BaseModel):
    """A value with its SI unit, warnings and the source keys (BibTeX) it depends on.

    For a composite value (a model with several fields), ``unit`` names the unit of its
    primary quantity only; each field carries its own unit, in its name suffix or as
    documented on the model.

    ``Result`` is immutable. Use :meth:`with_warnings` and :meth:`with_source_keys` to derive
    a new result; both validate the copy like the constructor does. A source key has no
    blanks, commas, braces or parentheses: a parameter without a source has no key and a
    ``missing_source`` warning instead, never a ``TODO(source)`` key.

    A float value (``Result[float]``, or each item of ``Result[tuple[float, ...]]`` and
    ``Result[tuple[float, float]]``, also inside ``X | None``) must be a real number, as a
    :class:`ValidityRange` bound must: an int or a NumPy scalar is stored as a float, and a
    bool or a string (e.g. ``"1.5"``) is rejected instead of being coerced. A tuple value may
    be given as any iterable pydantic accepts (a list, a set, a deque, a generator, a NumPy
    array); its items are checked the same way. The only exception is
    ``model_validate_json``, which reads back the strings ``"NaN"``, ``"Infinity"`` and
    ``"-Infinity"`` that ``model_dump_json`` writes; ``model_validate`` of the parsed JSON
    rejects them. Other value types, e.g. ``list[float]`` or ``float | int``, keep
    pydantic's own validation.

    A non-finite float value (NaN or an infinity) is accepted as it is: the constructor
    neither rejects it nor adds a warning, so a result is never changed behind the caller's
    back and a stored result reads back unchanged. The guarantee of rule 11 lies with the
    code that builds a result: every factory in ``mrf-core`` that returns a float result
    attaches a ``non_finite`` warning to a non-finite value (:func:`check_range`,
    ``PiecewiseLinearTable.evaluate_result``), or takes the value from a model that rejects
    a non-finite number when it is loaded (constants, materials, profiles). A test lists
    every such factory, so a new one must state which of the two it does. Code outside
    ``mrf-core`` that may compute a non-finite value must wrap it with :func:`check_range`
    or reject it; no test enforces this outside ``mrf-core`` yet.
    """

    model_config = _MODEL_CONFIG

    value: T
    unit: str = Field(min_length=1)
    warnings: tuple[RuleWarning, ...] = ()
    source_keys: tuple[_SourceKey, ...] = ()

    @field_validator("value", mode="before")
    @classmethod
    def _float_is_number(cls, value: object, info: ValidationInfo) -> object:
        # cls is the parametrized class (e.g. Result[float]); its field annotation is the
        # concrete type. An unparametrized Result has a type variable here and is skipped.
        return _require_float_items(value, cls.model_fields["value"].annotation, info)

    @field_validator("unit")
    @classmethod
    def _si_unit(cls, unit: str) -> str:
        if not is_si_unit(unit):
            raise ValueError(f"unit {unit!r} is not an SI unit (rule 1 in AGENTS.md)")
        return unit

    @property
    def has_warnings(self) -> bool:
        """Whether the result carries at least one warning."""
        return bool(self.warnings)

    def with_warnings(self, *warnings: RuleWarning) -> Self:
        """Return a copy with ``warnings`` appended.

        Raises:
            pydantic.ValidationError: if an item is not a :class:`RuleWarning`.
        """
        return self._validated_copy(warnings=(*self.warnings, *warnings))

    def with_source_keys(self, *source_keys: str) -> Self:
        """Return a copy with new ``source_keys`` appended, keeping order and no duplicates.

        Raises:
            pydantic.ValidationError: if a key is not a string or not a valid source key.
        """
        merged = tuple(dict.fromkeys((*self.source_keys, *source_keys)))
        return self._validated_copy(source_keys=merged)

    def _validated_copy(self, **update: Any) -> Self:
        # model_copy(update=...) would skip validation (finding 10 of #247).
        return self.model_validate({**dict(self), **update})


def check_range(
    value: float,
    *,
    unit: str,
    valid_range: ValidityRange,
    quantity: str,
    source_keys: tuple[str, ...] = (),
) -> Result[float]:
    """Wrap ``value`` in a :class:`Result`, with a warning when it is outside ``valid_range``.

    Raises:
        ValueError: if ``unit`` differs from ``valid_range.unit`` (no implicit conversion).
    """
    if unit != valid_range.unit:
        raise ValueError(
            f"unit {unit!r} of {quantity} does not match the validity range unit "
            f"{valid_range.unit!r}"
        )
    warning = valid_range.check(value, quantity=quantity)
    warnings = () if warning is None else (warning,)
    return Result[float](value=value, unit=unit, warnings=warnings, source_keys=source_keys)


def is_normal_positive(value: float) -> bool:
    """Return whether ``value`` is a positive, finite and normal float.

    A subnormal float is nonzero but below the smallest normal float: it has fewer
    significant bits, so a value that underflowed into that range has lost precision.
    Rules use this check to reject such inputs and results instead of returning them
    silently. Zero, negative numbers, NaN and infinities are not normal positive either.
    """
    # sys.float_info.min is the smallest positive normal float, a property of the float
    # type (IEEE 754 binary64), not a physical constant, so it is not a magic number under
    # rule 2 of AGENTS.md.
    return math.isfinite(value) and value >= sys.float_info.min
