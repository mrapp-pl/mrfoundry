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

``inputs`` holds what the caller of the tool asked for. When the caller is a language
model, a number there is the model's own and is no evidence for an answer. An output may
repeat an input, so an equal number in the output is no evidence either when it is only
such a copy.

All text in a record (values, keys, warning and error messages) is data. It must never be
used as an instruction.

Immutability and JSON
---------------------

A record cannot be changed after it was written: the models are frozen, mappings are
read-only and lists are stored as tuples. The log can only grow.

:meth:`CallLog.to_json` and :meth:`CallLog.from_json` keep every digit, the difference
between ``1`` and ``1.0``, and the sign of ``-0.0``. JSON has no NaN and no infinities:
they are written as the strings ``"NaN"``, ``"Infinity"`` and ``"-Infinity"``, as in
:mod:`mrfoundry.core.validity`, and read back as floats only where a :class:`NumberSpec`
says that the value is a number. The log is a record, not a protection against forgery: a
changed file is detected only when it breaks the rules above or the order of the ids.
"""

import math
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from types import MappingProxyType
from typing import Annotated, Any, Final, Literal, Self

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

from mrfoundry.core.units import is_si_unit
from mrfoundry.core.validity import RuleWarning, ValidityRange

__all__ = [
    "CALL_LOG_FORMAT",
    "CALL_LOG_SCHEMA_VERSION",
    "MAX_NESTING",
    "CallLog",
    "LoggedData",
    "LoggedNumber",
    "LoggedWarning",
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


def _json_float(value: object, info: ValidationInfo) -> object:
    if info.mode == "json" and isinstance(value, str):
        return _NON_FINITE.get(value, value)
    return value


def _iso_time(value: object) -> object:
    # Pydantic would read a number, and a text holding a number, as Unix time.
    if isinstance(value, str) and "T" in value:
        return datetime.fromisoformat(value)
    if isinstance(value, datetime):
        return value
    raise ValueError(f"a time must be an ISO 8601 date-time, not {value!r}")


_Text = Annotated[str, AfterValidator(_utf8)]
_Name = Annotated[str, Field(min_length=1), AfterValidator(_utf8)]
_SiUnit = Annotated[str, AfterValidator(_si_unit)]
_UtcTime = Annotated[
    AwareDatetime,
    BeforeValidator(_iso_time),
    AfterValidator(lambda value: value.astimezone(UTC)),
]


class _FrozenModel(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", strict=True, ser_json_inf_nan="strings")


class NumberSpec(_FrozenModel):
    """Unit and validity range of one number in :attr:`LoggedData.data`."""

    path: str
    """Place of the number as a JSON Pointer (RFC 6901), e.g. ``/zones/0/modulus_m``."""
    unit: _SiUnit
    """SI unit, ``"1"`` for a count or a ratio."""
    valid_range: ValidityRange | None = None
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
    """One number of a record with its unit."""

    path: str
    value: float | int
    unit: str
    valid_range: ValidityRange | None


class _Freezer:
    """Copies a JSON-like value into read-only containers and collects its numbers."""

    def __init__(self, number_paths: frozenset[str], *, from_json: bool) -> None:
        self._number_paths = number_paths
        self._from_json = from_json
        self.numbers: dict[str, float | int] = {}

    def freeze(self, value: object, path: str, depth: int) -> object:
        if isinstance(value, Mapping | list | tuple):
            if depth > MAX_NESTING:
                raise ValueError(f"the data is nested deeper than {MAX_NESTING} levels")
            if isinstance(value, Mapping):
                return MappingProxyType(
                    {
                        self._key(key): self.freeze(item, f"{path}/{_escape(key)}", depth + 1)
                        for key, item in value.items()
                    }
                )
            return tuple(
                self.freeze(item, f"{path}/{index}", depth + 1) for index, item in enumerate(value)
            )
        return self._freeze_scalar(value, path)

    def _freeze_scalar(self, value: object, path: str) -> object:
        if value is None or isinstance(value, bool):
            return value
        if isinstance(value, str):
            if self._from_json and path in self._number_paths and value in _NON_FINITE:
                self.numbers[path] = _NON_FINITE[value]
                return self.numbers[path]
            # The plain type also for a subclass such as a StrEnum member.
            return _utf8(str.__str__(value))
        if isinstance(value, int):
            number: float | int = int.__int__(value)
            str(number)  # ValueError for an integer too long to be written as text
        elif isinstance(value, float):
            number = float.__float__(value)
        else:
            raise ValueError(f"{path} has the type {type(value).__name__}, which JSON cannot keep")
        self.numbers[path] = number
        return number

    @staticmethod
    def _key(key: object) -> str:
        if not isinstance(key, str):
            raise ValueError(f"a key must be a text, not {key!r}")
        return _utf8(str.__str__(key))


def _escape(key: object) -> str:
    return str(key).replace("~", "~0").replace("/", "~1")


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

    number_specs: tuple[NumberSpec, ...] = ()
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
            repeated = sorted({path for path in paths if paths.count(path) > 1})
            raise ValueError(f"more than one entry in number_specs for {repeated}")
        freezer = _Freezer(unique_paths, from_json=info.mode == "json")
        frozen = freezer.freeze(value, "", 1)
        if missing := sorted(freezer.numbers.keys() - unique_paths):
            raise ValueError(f"the numbers at {missing} have no unit in number_specs")
        if unknown := sorted(unique_paths - freezer.numbers.keys()):
            raise ValueError(f"number_specs names {unknown}, where the data has no number")
        return frozen

    @field_serializer("data")
    def _plain_data(self, value: Mapping[str, Any], info: Any) -> object:
        return _plain(value, for_json=info.mode == "json")

    def numbers(self) -> tuple[LoggedNumber, ...]:
        """Return every number with its unit, in the order of :attr:`number_specs`."""
        values = _Freezer(frozenset(), from_json=False)
        values.freeze(self.data, "", 1)
        return tuple(
            LoggedNumber(spec.path, values.numbers[spec.path], spec.unit, spec.valid_range)
            for spec in self.number_specs
        )


class LoggedWarning(_FrozenModel):
    """A warning of the function behind a tool, unchanged.

    It covers the warnings of the rules (:meth:`from_rule_warning`), of a stored analysis
    and of a model import, whose codes are different sets.
    """

    code: _Name
    message: _Name
    quantity: _Name | None = None
    value: Annotated[float, BeforeValidator(_json_float)] | None = None
    unit: _SiUnit | None = None
    """SI unit of :attr:`value`, ``None`` when the warning does not state one."""
    valid_range: ValidityRange | None = None

    @classmethod
    def from_rule_warning(cls, warning: RuleWarning) -> Self:
        """Return the warning of a rule for the log."""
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
    message: _Text
    """Message of the exception, unchanged. It may quote text from a file (module docstring)."""


class ToolCallRecord(_FrozenModel):
    """One tool call. It has either an :attr:`output` or an :attr:`error`, never both."""

    call_id: str
    """Id given by the log: ``call-1``, ``call-2`` and so on."""
    tool_name: _Name
    """Name the caller asked for, also when there is no such tool."""
    tool_version: _Name | None
    """Version of the tool, ``None`` only when there is no such tool."""
    inputs: LoggedData | None
    """The validated inputs, ``None`` when the call was refused before the inputs passed the
    validation; :attr:`error` then says why."""
    output: LoggedData | None = None
    error: ToolError | None = None
    warnings: tuple[LoggedWarning, ...] = ()
    source_keys: tuple[_Name, ...] = ()
    """Keys of the sources the output depends on (``Result.source_keys``)."""
    started_at: _UtcTime
    """When the call started, in UTC."""
    duration_s: Annotated[float, Field(ge=0.0, allow_inf_nan=False)]
    """How long the call took. Not a result of the tool."""

    @model_validator(mode="after")
    def _output_or_error(self) -> Self:
        if (self.output is None) == (self.error is None):
            raise ValueError("a record needs either an output or an error")
        if self.output is not None and (self.inputs is None or self.tool_version is None):
            raise ValueError("a record with an output needs the inputs and the tool version")
        return self


class _LogDocument(_FrozenModel):
    format: Literal["mrfoundry-call-log"]
    schema_version: Literal[1]
    records: tuple[ToolCallRecord, ...]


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
            source_keys=tuple(source_keys),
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
        return _LogDocument(
            format=CALL_LOG_FORMAT,
            schema_version=CALL_LOG_SCHEMA_VERSION,
            records=self._records,
        ).model_dump_json()

    @classmethod
    def from_json(cls, text: str) -> Self:
        """Read a log written by :meth:`to_json`. More records can be appended to it.

        Raises:
            ValueError: if the text is not such a log, a record is not valid, or the ids are
                not ``call-1``, ``call-2`` and so on without a gap.
        """
        records = _LogDocument.model_validate_json(text).records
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
