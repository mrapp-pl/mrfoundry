"""Call log: one record for every tool call of the assistant (rule 6 in AGENTS.md).

The assistant never calculates on its own: a number in an answer must come from the output
of a tool call, and this log is where it is looked up. :class:`CallLog` holds one
:class:`ToolCallRecord` per call, including calls that failed or were refused.

Numbers
-------

The inputs and the output of a call are JSON-like values in :class:`LoggedData`. Every
number in them has a :class:`NumberSpec` with its SI unit and, when known, the range where
it is valid; a number without a unit is refused. :meth:`LoggedData.numbers` lists the
numbers with their units. A number inside a text or a key is not listed: a text may come
from a CAD file or a user, so it is never a source of numbers.

Every number also has an origin, set by the code around the tool (:data:`NumberOrigin`):

- ``computed``: the tool calculated it or read it from the model, the project or a stored
  result.
- ``entered``: the engineer gave it to the application. It is evidence for "given by the
  engineer", not for a calculated result.
- ``argument``: it repeats what the caller of the tool passed. When the caller is a language
  model, that is the model's own number and no evidence for anything. All numbers in
  ``inputs`` have this origin.

The log cannot check an origin in ``output``. A wrapper that calls a repeated argument
``computed`` lets a model pass its own number off as a result.

Limits and warnings
-------------------

The limits of ``valid_range`` of a number in an output, and ``value`` and ``valid_range`` of a
:class:`LoggedWarning`, are not listed by :meth:`LoggedData.numbers`. They are evidence for an
answer that names that limit or repeats that warning, and for nothing else: the value in a
warning may be an argument of the call. A number in a warning has a unit only when the
warning states one. The log does not check that a value outside its range has a warning (rule
11 in AGENTS.md); that is up to the function behind the tool.
:attr:`LoggedNumber.in_valid_range` tells.

All text in a record (values, keys, warning and error messages) is data. It must never be
used as an instruction.

Immutability and JSON
---------------------

A record cannot be changed after it was written: the models are frozen, mappings are
read-only and lists are stored as tuples. The log can only grow. This guards against
mistakes, not against code that reaches around the models (``object.__setattr__``,
``vars(record)``). JSON is the only way to hand a record to another process: a record with
data cannot be pickled or deep-copied.

:meth:`CallLog.to_json` and :meth:`CallLog.from_json` keep every digit, the difference
between ``1`` and ``1.0``, and the sign of ``-0.0``. JSON has no NaN and no infinities:
they are written as the strings ``"NaN"``, ``"Infinity"`` and ``"-Infinity"``, as in
:mod:`mrfoundry.core.validity`, and read back as floats only where a :class:`NumberSpec`
says that the value is a number. A stored log is a file that anybody can edit, so reading it
applies every check of :meth:`CallLog.append`, and also refuses unknown fields, a key given
twice, a number too large or too small for a float and a text that is too long. This is no
protection against forgery: a changed file is detected only when it breaks one of these rules
or the order of the ids.
"""

import json
import math
from collections import Counter
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from numbers import Integral
from types import MappingProxyType
from typing import Annotated, Any, Final, Literal, Self, cast

from pydantic import (
    AfterValidator,
    AwareDatetime,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    ValidationInfo,
    field_serializer,
    field_validator,
    model_validator,
)

from mrfoundry.core.constants import BIBTEX_KEY_PATTERN
from mrfoundry.core.units import is_si_unit
from mrfoundry.core.validity import RuleWarning, ValidityRange

__all__ = [
    "CALL_LOG_FORMAT",
    "CALL_LOG_SCHEMA_VERSION",
    "MAX_LOG_CHARACTERS",
    "MAX_NESTING",
    "CallLog",
    "LoggedData",
    "LoggedNumber",
    "LoggedWarning",
    "NumberOrigin",
    "NumberSpec",
    "ToolCallRecord",
    "ToolError",
]

CALL_LOG_FORMAT: Final = "mrfoundry-call-log"
"""Value of ``format`` in the JSON document of a log."""

CALL_LOG_SCHEMA_VERSION: Final = 1
"""Version of the JSON document of a log. A log of another version is refused."""

MAX_NESTING: Final = 32
"""Largest depth of lists and mappings inside :attr:`LoggedData.data`. A limit of the file
format, not a physical constant: it keeps every record readable by the JSON parser."""

MAX_LOG_CHARACTERS: Final = 16 * 1024 * 1024
"""Longest JSON document that :meth:`CallLog.from_json` reads by default. A limit against a
damaged or hostile file, not a physical constant."""

NumberOrigin = Literal["computed", "entered", "argument"]
"""Where a number comes from (module docstring, "Numbers")."""

_CALL_ID_PREFIX: Final = "call-"

_NON_FINITE: Final[Mapping[str, float]] = MappingProxyType(
    {"NaN": math.nan, "Infinity": math.inf, "-Infinity": -math.inf}
)
"""How a non-finite float is written in JSON."""


def _utf8(text: str) -> str:
    try:
        text.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise ValueError(f"text cannot be encoded as UTF-8: {text!r}") from exc
    return text


def _si_unit(unit: str) -> str:
    if not is_si_unit(unit):
        raise ValueError(f"unit {unit!r} is not an SI unit (rule 1 in AGENTS.md)")
    return unit


def _escaped_utf8(value: object) -> object:
    # A failed call must always leave a record, also when the message quotes a file name that
    # is not valid UTF-8. Such characters are written as escapes, e.g. \udcff.
    if isinstance(value, str):
        return value.encode("utf-8", "backslashreplace").decode("utf-8")
    return value


def _exact_float(value: object, info: ValidationInfo) -> object:
    if value is None:
        return None
    if info.mode == "json" and isinstance(value, str):
        value = _NON_FINITE.get(value, value)
    # Pydantic would also convert a Decimal or a Fraction, and round it.
    if not isinstance(value, float | Integral) or isinstance(value, bool):
        raise ValueError(f"expected a number, not {value!r}")
    if isinstance(value, Integral):
        try:
            exact = int(float(value)) == int(value)
        except OverflowError:
            exact = False
        if not exact:
            raise ValueError("the integer has more digits than a float can keep")
    return value


def _not_a_text(value: object) -> object:
    # tuple("abc") would give three keys.
    if isinstance(value, str):
        raise ValueError(f"expected a sequence of texts, not the text {value!r}")
    return tuple(value) if isinstance(value, Sequence) else value


def _unchecked(value: object, info: ValidationInfo) -> object:
    # A range has its own model config, so an instance would be trusted (see _FrozenModel),
    # and an integer limit would be rounded.
    if not isinstance(value, ValidityRange | dict):
        return value
    fields = dict(value)
    for limit in fields.keys() & {"min", "max"}:
        if isinstance(fields[limit], Integral):
            _exact_float(fields[limit], info)
    return fields


def _to_utc(value: datetime) -> datetime:
    try:
        return value.astimezone(UTC)
    except OverflowError as exc:
        raise ValueError(f"the time {value.isoformat()} has no equivalent in UTC") from exc


def _iso_time(value: object) -> object:
    # Pydantic would read a number, and a text holding a number, as Unix time.
    if isinstance(value, str) and "T" in value:
        return datetime.fromisoformat(value)
    if isinstance(value, datetime):
        return value
    raise ValueError(f"a time must be an ISO 8601 date-time, not {value!r}")


_FIRST_ERROR: Final = Field(fail_fast=True)
"""Stops at the first wrong item. The errors of a million items would fill the memory."""

_AnyText = Annotated[str, BeforeValidator(_escaped_utf8)]
_Name = Annotated[str, Field(min_length=1), AfterValidator(_utf8)]
_SiUnit = Annotated[str, AfterValidator(_si_unit)]
_Range = Annotated[ValidityRange, BeforeValidator(_unchecked)]
_SourceKey = Annotated[str, Field(pattern=BIBTEX_KEY_PATTERN)]
_UtcTime = Annotated[
    AwareDatetime,
    BeforeValidator(_iso_time),
    AfterValidator(_to_utc),
]


class _FrozenModel(BaseModel):
    # Instances are checked again: model_copy and model_construct skip the validation.
    model_config = ConfigDict(
        frozen=True,
        extra="forbid",
        strict=True,
        ser_json_inf_nan="strings",
        revalidate_instances="always",
    )


class NumberSpec(_FrozenModel):
    """Unit, origin and validity range of one number in :attr:`LoggedData.data`."""

    path: str
    """Place of the number as a JSON Pointer (RFC 6901), e.g. ``/zones/0/modulus_m``."""
    unit: _SiUnit
    """SI unit, ``"1"`` for a count or a ratio."""
    origin: NumberOrigin
    """Where the number comes from. It has no default, so that nobody forgets it."""
    valid_range: _Range | None = None
    """Range where the value is valid, ``None`` when the tool states none."""

    @model_validator(mode="after")
    def _same_unit(self) -> Self:
        if self.valid_range is not None and self.valid_range.unit != self.unit:
            raise ValueError(
                f"the range of {self.path} is in the unit {self.valid_range.unit!r}, "
                f"the number in {self.unit!r}"
            )
        return self


@dataclass(frozen=True, slots=True)
class LoggedNumber:
    """One number of a record with its unit and origin."""

    path: str
    value: float | int
    unit: str
    origin: NumberOrigin
    valid_range: ValidityRange | None

    @property
    def in_valid_range(self) -> bool | None:
        """Whether the value lies in its range (NaN never does), ``None`` without a range."""
        return None if self.valid_range is None else self.valid_range.contains(self.value)


class _Freezer:
    """Copies a JSON-like value into read-only containers and collects its numbers.

    A place is a tuple of keys and is only written as a path for an error message. Otherwise a
    small file with a long key above many items would need a huge amount of memory or time.
    """

    def __init__(self, number_paths: frozenset[str], *, from_json: bool) -> None:
        self._number_paths = {_place(path): path for path in number_paths}
        self._from_json = from_json
        self.numbers: dict[str, float | int] = {}

    def freeze(self, value: object, place: tuple[str, ...] = ()) -> object:
        if isinstance(value, Mapping | list | tuple):
            if len(place) >= MAX_NESTING:
                raise ValueError(f"the data is nested deeper than {MAX_NESTING} levels")
            if isinstance(value, Mapping):
                return self._freeze_mapping(value, place)
            return tuple(
                self.freeze(item, (*place, str(index))) for index, item in enumerate(value)
            )
        return self._freeze_scalar(value, place)

    def _freeze_mapping(
        self, value: Mapping[object, object], place: tuple[str, ...]
    ) -> Mapping[str, object]:
        frozen: dict[str, object] = {}
        for raw_key, item in value.items():
            key = self._key(raw_key)
            if key in frozen:
                raise ValueError(f"the key {key!r} occurs twice")
            frozen[key] = self.freeze(item, (*place, key))
        return MappingProxyType(frozen)

    def _freeze_scalar(self, value: object, place: tuple[str, ...]) -> object:
        if value is None or isinstance(value, bool):
            return value
        if isinstance(value, str):
            if self._from_json and value in _NON_FINITE and place in self._number_paths:
                return self._number(_NON_FINITE[value], place)
            # The plain type also for a subclass such as a StrEnum member.
            return _utf8(str.__str__(value))
        if isinstance(value, int):
            number = int.__int__(value)
            str(number)  # ValueError for an integer too long to be written as text
            return self._number(number, place)
        if isinstance(value, float):
            return self._number(float.__float__(value), place)
        raise ValueError(
            f"{_path(place)} has the type {type(value).__name__}, which JSON cannot keep"
        )

    def _number(self, number: float | int, place: tuple[str, ...]) -> float | int:
        if place not in self._number_paths:
            raise ValueError(f"the number at {_path(place)} has no unit in number_specs")
        self.numbers[self._number_paths[place]] = number
        return number

    @staticmethod
    def _key(key: object) -> str:
        if not isinstance(key, str):
            raise ValueError(f"a key must be a text, not {key!r}")
        return _utf8(str.__str__(key))


def _path(place: tuple[str, ...]) -> str:
    return "".join(f"/{key.replace('~', '~0').replace('/', '~1')}" for key in place)


def _place(path: str) -> tuple[str, ...] | None:
    """Return the place that is written as ``path``, ``None`` when no place is."""
    place = tuple(key.replace("~1", "/").replace("~0", "~") for key in path.split("/")[1:])
    return place if _path(place) == path else None


def _plain(value: object, *, for_json: bool) -> object:
    """Return ``value`` with plain dicts and lists instead of the read-only containers."""
    if isinstance(value, Mapping):
        return {key: _plain(item, for_json=for_json) for key, item in value.items()}
    if isinstance(value, tuple):
        return [_plain(item, for_json=for_json) for item in value]
    if for_json and isinstance(value, float) and not math.isfinite(value):
        return next(
            text
            for text, number in _NON_FINITE.items()
            if number == value or (math.isnan(number) and math.isnan(value))
        )
    return value


class LoggedData(_FrozenModel):
    """JSON-like data in which every number has a unit (module docstring, "Numbers").

    ``data`` accepts mappings with text keys, lists, tuples, texts, booleans, ``None``, ints
    and floats. Anything else is refused instead of being converted, e.g. a NumPy array or
    a ``numpy.float32``. A field name should still end in the unit (``modulus_m``).
    """

    number_specs: Annotated[tuple[NumberSpec, ...], _FIRST_ERROR] = ()
    """One entry per number in :attr:`data`, no more and no fewer."""
    # Declared after number_specs: its validator needs them.
    data: Mapping[str, Any]
    """The data in read-only containers; a list is stored as a tuple."""

    @field_validator("data", mode="plain")
    @classmethod
    def _frozen_with_units(cls, value: object, info: ValidationInfo) -> object:
        if "number_specs" not in info.data:
            raise ValueError("the data cannot be checked without valid number_specs")
        if not isinstance(value, Mapping):
            raise ValueError(f"data must be a mapping, not {type(value).__name__}")
        paths = [spec.path for spec in info.data["number_specs"]]
        unique_paths = frozenset(paths)
        if len(unique_paths) != len(paths):
            repeated = sorted(path for path, count in Counter(paths).items() if count > 1)
            raise ValueError(f"more than one entry in number_specs for {repeated}")
        freezer = _Freezer(unique_paths, from_json=info.mode == "json")
        frozen = freezer.freeze(value)
        if unknown := sorted(unique_paths - freezer.numbers.keys()):
            raise ValueError(f"number_specs names {unknown}, where the data has no number")
        return frozen

    @field_serializer("data")
    def _plain_data(self, value: Mapping[str, Any], info: Any) -> object:
        return _plain(value, for_json=info.mode == "json")

    def numbers(self) -> tuple[LoggedNumber, ...]:
        """Return every number with its unit, in the order of :attr:`number_specs`."""
        values = _Freezer(frozenset(spec.path for spec in self.number_specs), from_json=False)
        values.freeze(self.data)
        return tuple(
            LoggedNumber(
                spec.path, values.numbers[spec.path], spec.unit, spec.origin, spec.valid_range
            )
            for spec in self.number_specs
        )


class LoggedWarning(_FrozenModel):
    """A warning of the function behind a tool.

    ``code`` is a text because the rules, a stored analysis and a model import have different
    sets of codes. :meth:`from_rule_warning` takes over a warning of the rules.
    """

    code: _Name
    message: Annotated[_AnyText, Field(min_length=1)]
    quantity: _Name | None = None
    value: Annotated[float, BeforeValidator(_exact_float)] | None = None
    unit: _SiUnit | None = None
    """SI unit of :attr:`value`, ``None`` when the warning does not state one."""
    valid_range: _Range | None = None
    from_project: bool = False
    """Whether the text comes from the project file, which can hold any text, and not from the
    program. The code that takes the warning from the project says so, also when it changes the
    text: the wording cannot tell the two apart."""

    @model_validator(mode="after")
    def _same_unit(self) -> Self:
        if self.valid_range is not None and self.valid_range.unit != self.unit:
            raise ValueError(
                f"the range of the warning is in the unit {self.valid_range.unit!r}, "
                f"its value in {self.unit!r}"
            )
        return self

    @classmethod
    def from_rule_warning(cls, warning: RuleWarning) -> Self:
        """Return the warning of a rule for the log, with every field it has.

        A :class:`~mrfoundry.core.validity.RuleWarning` states a unit only in its range, so
        without a range :attr:`unit` is ``None``.
        """
        return cls(
            code=warning.code.value,
            message=warning.message,
            quantity=warning.quantity,
            value=warning.value,
            unit=None if warning.valid_range is None else warning.valid_range.unit,
            valid_range=warning.valid_range,
        )


class ToolError(_FrozenModel):
    """Why a call has no output."""

    type: _Name
    """Name of the exception class."""
    message: _AnyText
    """Message of the exception. It may quote text from a file (module docstring). Characters
    that UTF-8 does not have are written as escapes such as ``\\udcff``."""


class ToolCallRecord(_FrozenModel):
    """One tool call. It has either an :attr:`output` or an :attr:`error`, never both."""

    call_id: str
    """Id given by the log: ``call-1``, ``call-2`` and so on."""
    tool_name: _AnyText
    """Name the caller asked for, also when there is no such tool."""
    tool_version: _Name | None
    """Version of the tool, ``None`` when there is no such tool or the call was not run."""
    inputs: LoggedData | None
    """The validated inputs, ``None`` when the call was refused or dropped before the inputs
    passed the validation; :attr:`error` then says why."""
    output: LoggedData | None = None
    error: ToolError | None = None
    warnings: Annotated[tuple[LoggedWarning, ...], _FIRST_ERROR] = ()
    source_keys: Annotated[tuple[_SourceKey, ...], _FIRST_ERROR, BeforeValidator(_not_a_text)] = ()
    """Keys of the sources the output depends on (``Result.source_keys``)."""
    started_at: _UtcTime
    """When the call started, in UTC."""
    duration_s: Annotated[float, BeforeValidator(_exact_float), Field(ge=0.0, allow_inf_nan=False)]
    """How long the call took. Not a result of the tool."""

    @model_validator(mode="after")
    def _output_or_error(self) -> Self:
        if (self.output is None) == (self.error is None):
            raise ValueError("a record needs either an output or an error")
        if self.output is not None and self.inputs is None:
            raise ValueError("a record with an output needs the inputs")
        if self.inputs is not None and self.tool_version is None:
            raise ValueError("validated inputs need the version of the tool")
        if self.inputs is not None and any(
            spec.origin != "argument" for spec in self.inputs.number_specs
        ):
            raise ValueError("every number in the inputs must have the origin 'argument'")
        return self


class _LogDocument(_FrozenModel):
    format: Literal["mrfoundry-call-log"]
    schema_version: Literal[1]
    records: Annotated[tuple[ToolCallRecord, ...], _FIRST_ERROR]


class CallLog:
    """The records of one conversation, in the order of the calls. It can only grow.

    Not safe for concurrent :meth:`append` calls from several threads.
    """

    __slots__ = ("_records",)

    def __init__(self) -> None:
        self._records: tuple[ToolCallRecord, ...] = ()

    def append(
        self,
        *,
        tool_name: str,
        tool_version: str | None,
        inputs: LoggedData | None,
        started_at: datetime,
        duration_s: float,
        output: LoggedData | None = None,
        error: ToolError | None = None,
        warnings: Sequence[LoggedWarning] = (),
        source_keys: Sequence[str] = (),
    ) -> ToolCallRecord:
        """Write one record and return it. The log gives it the next id.

        Raises:
            pydantic.ValidationError: if the record is not valid. The log is unchanged then.
        """
        record = ToolCallRecord(
            call_id=_call_id(len(self._records)),
            tool_name=tool_name,
            tool_version=tool_version,
            inputs=inputs,
            output=output,
            error=error,
            warnings=tuple(warnings),
            source_keys=cast("tuple[str, ...]", source_keys),  # the model converts it
            started_at=started_at,
            duration_s=duration_s,
        )
        self._records = (*self._records, record)
        return record

    @property
    def records(self) -> tuple[ToolCallRecord, ...]:
        """All records, the oldest first."""
        return self._records

    def get(self, call_id: str) -> ToolCallRecord:
        """Return the record with this id.

        Raises:
            KeyError: if there is none.
        """
        for record in self._records:
            if record.call_id == call_id:
                return record
        raise KeyError(call_id)

    def __len__(self) -> int:
        return len(self._records)

    def __iter__(self) -> Iterator[ToolCallRecord]:
        return iter(self._records)

    def to_json(self) -> str:
        """Return the log as a JSON document."""
        # The records were checked by append or from_json.
        return _LogDocument.model_construct(
            format=CALL_LOG_FORMAT,
            schema_version=CALL_LOG_SCHEMA_VERSION,
            records=self._records,
        ).model_dump_json()

    @classmethod
    def from_json(cls, text: str, *, max_characters: int = MAX_LOG_CHARACTERS) -> Self:
        """Read a log written by :meth:`to_json`. More records can be appended to it.

        Args:
            text: The JSON document.
            max_characters: Longest text to read. :meth:`to_json` has no limit.

        Raises:
            ValueError: if the text is too long or not such a log, a record is not valid, or
                the ids are not ``call-1``, ``call-2`` and so on without a gap.
        """
        if len(text) > max_characters:
            raise ValueError(f"the call log is longer than {max_characters} characters")
        records = _LogDocument.model_validate_json(text).records
        # Pydantic keeps the last of two equal keys, reads 1e999 as infinity and 1e-999 as
        # zero, and takes a bare NaN. This runs second, because the parser of Pydantic has a
        # limit on the depth.
        json.loads(
            text,
            object_pairs_hook=_check_keys,
            parse_float=_check_float,
            parse_constant=_refuse_constant,
        )
        for index, record in enumerate(records):
            if record.call_id != _call_id(index):
                raise ValueError(
                    f"record {index + 1} of the call log has the id {record.call_id!r} "
                    f"instead of {_call_id(index)!r}"
                )
        log = cls()
        log._records = records
        return log


def _call_id(index: int) -> str:
    return f"{_CALL_ID_PREFIX}{index + 1}"


def _check_keys(pairs: list[tuple[str, object]]) -> None:
    repeated = [key for key, count in Counter(key for key, _ in pairs).items() if count > 1]
    if repeated:
        raise ValueError(f"the call log has the keys {repeated} twice in one object")


def _check_float(text: str) -> None:
    value = float(text)
    mantissa = text.lower().partition("e")[0]
    if not math.isfinite(value) or (value == 0 and mantissa.strip("-0.")):
        raise ValueError(f"the number {text} is too large or too small for a float")


def _refuse_constant(name: str) -> None:
    raise ValueError(f"{name} is not JSON; the log writes it as a text")
