"""The numbers of a call log that an answer may quote, with what their names say.

Built from :class:`mrfoundry.assistant.call_log.CallLog`; it adds no second format. A number is
a source when it stands in the output of a call that succeeded, its origin in the log is not
``argument``, and it is no copy of an input of that call: the inputs are chosen by the language
model. The copies are found here a second time, because the log cannot check an origin. The
bounds of a validity range and the length of a list in the output are sources too.
"""

import contextlib
import math
import re
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, replace
from typing import Any, Final

from mrfoundry.assistant.call_log import CallLog, LoggedData, LoggedNumber, ToolCallRecord
from mrfoundry.assistant.lexicon_types import KINDS, MARK_TOKENS, OBJECT_LOG_NAMES
from mrfoundry.assistant.text_context import label_object
from mrfoundry.assistant.text_units import Exponents, unit_exponents
from mrfoundry.core.units import si_unit_id_suffix

__all__ = ["LogSource", "log_sources", "log_texts"]

_ID_KEYS: Final = ("label", "id", "number")
_FILLERS: Final = frozenset({"count", "to", "of", "per", "across", "is", "number", "feeding"})
"""Words in a name that say nothing on their own."""
_COUNT_NAME_RE: Final = re.compile(r"_count$|^number_of_")
_TRAILING_DIGITS_RE: Final = re.compile(r"(\d+)$")
_BOUND_MARKS: Final = frozenset({"required", "minimum", "maximum", "limit"})


@dataclass(frozen=True, slots=True)
class LogSource:
    """One number in the log that can be the source of a number in an answer."""

    call_id: str
    tool_name: str
    path: str
    """JSON Pointer in the output; ``#min``, ``#max`` and ``#count`` mark a bound of the range
    of that number and the length of a list."""
    value: float | int
    unit: str
    exponents: Exponents
    name: str
    """The key of the number, with its unit suffix."""
    kinds: frozenset[str] = frozenset()
    objects: frozenset[str] = frozenset()
    marks: frozenset[str] = frozenset()
    """The words of :attr:`name` that are no kind, no part and no unit, e.g. "required"."""
    labels: frozenset[tuple[str, int]] = frozenset()
    """The numbered parts it belongs to, e.g. ``("zone", 2)``."""
    context: frozenset[tuple[str, int]] = frozenset()
    """Numbered parts in the arguments of the call: a riser for zone 3."""
    run_texts: tuple[str, ...] = ()
    """The texts in the arguments of the call, such as a name."""
    limits: tuple[float, ...] = ()
    """Limits of this value in the same result, in :attr:`unit`."""
    has_warning: bool = False
    is_count: bool = False
    is_bound: bool = False
    is_entered: bool = False
    """The engineer entered it in the application. It is no calculated result."""
    is_input: bool = False
    """An argument of the call or a copy of one. It is no evidence for an answer."""


_PLURAL_RE: Final = re.compile(r"(?<![a-z])[a-z]+[^su\W_]s(?![a-z])")


def _keys(path: str) -> list[str]:
    return [key.replace("~1", "/").replace("~0", "~") for key in path.split("/")[1:]]


def _kinds(names: list[str], exponents: Exponents) -> frozenset[str]:
    """Return the kinds the nearest name states, else the only kind with this unit."""
    possible = {
        name: kind for name, kind in KINDS.items() if unit_exponents(kind.unit) == exponents
    }
    for name in names:
        if found := frozenset(k for k, kind in possible.items() if kind.log_name.search(name)):
            return found - {"ratio", "fraction"} or found  # "yield_ratio" is a yield
    return frozenset(possible) if len(possible) == 1 and exponents else frozenset()


def _names_of(patterns: Mapping[str, re.Pattern[str]], name: str) -> frozenset[str]:
    return frozenset(key for key, pattern in patterns.items() if pattern.search(name))


def _marks(leaf: str, unit: str) -> frozenset[str]:
    """Return what a name says beside its kind, its part and its unit."""
    rest = leaf
    if unit != "1":
        with contextlib.suppress(ValueError):  # a unit without a suffix
            rest = leaf.removesuffix(f"_{si_unit_id_suffix(unit)}")
    kinds = [found for kind in KINDS.values() if (found := kind.log_name.search(rest))]
    # The longest name first: "extension_factor" is one kind, not "factor" with a rest.
    for name in sorted({found[0] for found in kinds}, key=len, reverse=True):
        rest = re.sub(rf"(?<![a-z]){re.escape(name)}(?![a-z])", "_", rest)
    for pattern in OBJECT_LOG_NAMES.values():
        rest = pattern.sub("_", rest)
    words = (word for word in re.split(r"[\W_]+", rest) if len(word) > 1 and word not in _FILLERS)
    return frozenset(MARK_TOKENS.get(word, word) for word in words)


def _objects(names: list[str]) -> frozenset[str]:
    return next(
        (found for name in names if (found := _names_of(OBJECT_LOG_NAMES, name))), frozenset()
    )


def _id_of(value: object) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str) and (match := _TRAILING_DIGITS_RE.search(value)):
        return int(match[1])
    return None


def _item_id(item: object, name: str, position: int) -> int:
    """Return the number of a list item: what it says itself, else its position from 1."""
    if isinstance(item, Mapping):
        for key in (*_ID_KEYS, name, *(f"{name}_{key}" for key in _ID_KEYS)):
            if (number := _id_of(item.get(key))) is not None:
                return number
    return position + 1


def _is_id(number: LoggedNumber) -> bool:
    """Whether a number only names a part, e.g. ``/zones/0/label``."""
    if number.unit != "1" or not isinstance(number.value, int):
        return False
    leaf = _leaf(number.path).lower()
    names = (
        name
        for part in OBJECT_LOG_NAMES
        # "zone_a" and "zone_b" are the two zones of a neck.
        for name in (part, *(f"{part}_{k}" for k in (*_ID_KEYS, "a", "b")))
    )
    return leaf in _ID_KEYS or leaf in names


def _own_labels(data: Mapping[str, Any]) -> frozenset[tuple[str, int]]:
    """Return labels such as ``{"zone": 2}`` or ``{"zone_id": 2}`` in one mapping."""
    labels = set()
    for name in OBJECT_LOG_NAMES:
        for key in (name, *(f"{name}_{key}" for key in _ID_KEYS)):
            if (number := _id_of(data.get(key))) is not None:
                labels.add((label_object(name), number))
    return frozenset(labels)


def _labels(data: Mapping[str, Any], path: str) -> frozenset[tuple[str, int]]:
    """Return the numbered parts on the way to ``path``."""
    labels: set[tuple[str, int]] = set()
    node: Any = data
    objects: frozenset[str] = frozenset()
    for key in _keys(path):
        if isinstance(node, Mapping):
            labels |= _own_labels(node)
            objects = _names_of(OBJECT_LOG_NAMES, key)
            node = node[key]
        else:
            position = int(key)
            node = node[position]
            labels |= {(label_object(name), _item_id(node, name, position)) for name in objects}
    return frozenset(labels)


def _leaf(path: str) -> str:
    return next((key for key in reversed(_keys(path)) if not key.isdigit()), "")


def _parent(path: str) -> str:
    keys = _keys(path)
    while keys and keys[-1].isdigit():
        keys.pop()
    return "/".join(keys[:-1])


def _source(record: ToolCallRecord, data: Mapping[str, Any], number: LoggedNumber) -> LogSource:
    exponents = unit_exponents(number.unit)
    keys = [key.lower() for key in reversed(_keys(number.path)) if not key.isdigit()]
    # A tool for "hot_spots" returns the values of the casting as well.
    tool_name = _PLURAL_RE.sub("", record.tool_name.lower())
    names = [*keys, tool_name]
    leaf = names[0]
    labels = _labels(data, number.path)
    if record.inputs is not None and not labels:
        labels = _own_labels(record.inputs.data)
    marks = _marks(leaf, number.unit)
    return LogSource(
        record.call_id,
        record.tool_name,
        number.path,
        number.value,
        number.unit,
        exponents,
        leaf,
        kinds=_kinds(names, exponents),
        objects=_objects(names),
        marks=marks,
        labels=labels,
        context=frozenset() if record.inputs is None else _own_labels(record.inputs.data),
        run_texts=() if record.inputs is None else tuple(_texts(record.inputs.data)),
        has_warning=bool(record.warnings),
        is_count=_COUNT_NAME_RE.search(leaf) is not None and isinstance(number.value, int),
        is_bound="limit" in marks,
        is_entered=number.origin == "entered",
    )


def _is_limit_of(limit: LogSource, source: LogSource) -> bool:
    """Whether ``limit`` bounds ``source``: same unit and kind, in the same mapping or above."""
    return (
        limit.path != source.path
        and bool(limit.marks & _BOUND_MARKS)
        and limit.exponents == source.exponents
        and (limit.kinds == source.kinds or not limit.kinds)
        and (_parent(source.path) + "/").startswith(
            _parent(limit.path) + "/" if _parent(limit.path) else ""
        )
    )


def _numbers(data: LoggedData) -> Iterator[LoggedNumber]:
    for number in data.numbers():
        if math.isfinite(number.value):
            yield number


def _record_sources(record: ToolCallRecord) -> Iterator[LogSource]:
    inputs: list[LogSource] = []
    if record.inputs is not None:
        inputs = [
            replace(
                _source(record, record.inputs.data, number),
                is_input=True,
                path=f"inputs#{number.path}",
            )
            for number in _numbers(record.inputs)
        ]
    yield from inputs
    if record.output is None:
        return
    outputs = [
        (number, _source(record, record.output.data, number))
        for number in _numbers(record.output)
        if not _is_id(number)
    ]
    copies = {(source.name, source.value, source.unit) for source in inputs}
    for number, source in outputs:
        limits = [s.value for _, s in outputs if _is_limit_of(s, source)]
        limits += [s.value for s in inputs if _is_limit_of(replace(s, path=""), source)]
        ranges = [] if number.valid_range is None else [number.valid_range]
        ranges += [
            warning.valid_range
            for warning in record.warnings
            if warning.valid_range is not None
            and warning.valid_range.unit == source.unit
            and warning.quantity in (source.name, None)
        ]
        limits += [
            bound for limit in ranges for bound in (limit.min, limit.max) if math.isfinite(bound)
        ]
        is_copy = number.origin == "argument" or (
            number.origin == "computed" and (source.name, source.value, source.unit) in copies
        )
        yield replace(source, limits=tuple(limits), is_input=is_copy)
        if number.valid_range is not None:
            for mark, bound in (("min", number.valid_range.min), ("max", number.valid_range.max)):
                if math.isfinite(bound):
                    yield replace(
                        source,
                        path=f"{source.path}#{mark}",
                        value=bound,
                        marks=source.marks | {"limit"},
                        is_bound=True,
                        is_entered=False,
                    )
    for index, warning in enumerate(record.warnings):
        if warning.valid_range is None:
            continue
        name = (warning.quantity or record.tool_name).lower()
        exponents = unit_exponents(warning.valid_range.unit)
        for mark, bound in (("min", warning.valid_range.min), ("max", warning.valid_range.max)):
            if math.isfinite(bound):
                yield LogSource(
                    record.call_id,
                    record.tool_name,
                    f"warnings/{index}#{mark}",
                    bound,
                    warning.valid_range.unit,
                    exponents,
                    name,
                    kinds=_kinds([name], exponents),
                    objects=_objects([name]),
                    marks=_marks(name, warning.valid_range.unit) | {"limit"},
                    has_warning=True,
                    is_bound=True,
                )
    yield from _counts(record, record.output.data, "", record.tool_name.lower())


def _counts(record: ToolCallRecord, node: object, path: str, name: str) -> Iterator[LogSource]:
    """Yield the length of every list in the output."""
    if isinstance(node, Mapping):
        for key, item in node.items():
            pointer = f"{path}/{key.replace('~', '~0').replace('/', '~1')}"
            yield from _counts(record, item, pointer, key.lower())
    elif isinstance(node, tuple):
        yield LogSource(
            record.call_id,
            record.tool_name,
            f"{path}#count",
            len(node),
            "1",
            (),
            name,
            objects=_objects([name]),
            marks=_marks(name, "1"),  # "zone_warnings" are no zones
            has_warning=bool(record.warnings),
            is_count=True,
        )
        for index, item in enumerate(node):
            yield from _counts(record, item, f"{path}/{index}", name)


def log_sources(log: CallLog) -> tuple[LogSource, ...]:
    """Return every number of ``log`` that an answer can quote, and the inputs of the calls."""
    return tuple(source for record in log for source in _record_sources(record))


def _texts(node: object) -> Iterator[str]:
    if isinstance(node, str):
        yield node
    elif isinstance(node, Mapping):
        for item in node.values():
            yield from _texts(item)
    elif isinstance(node, tuple):
        for item in node:
            yield from _texts(item)


def log_texts(log: CallLog) -> tuple[str, ...]:
    """Return the texts in the outputs of ``log``. They are data and no source of numbers."""
    return tuple(
        text for record in log if record.output is not None for text in _texts(record.output.data)
    )
