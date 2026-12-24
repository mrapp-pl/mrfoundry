"""Writes one entry of the call log as a phrase: ``modulus of zone 1: 16.2 mm``.

The phrase always names the quantity and the part. So a reference to the wrong entry shows a
true statement about something else, not a false value.

Unit and rounding follow one rule, which the model cannot influence:

* Lengths are in mm, areas in cm2, volumes in cm3, flows in cm3/s, temperatures in degrees C and
  yields in percent. Every other value keeps its SI unit; a temperature difference stays in K.
* A computed value has :data:`DIGITS` significant digits, and all digits before the decimal mark.
  It gets more, up to :data:`MAX_DIGITS`, as long as rounding moves it onto, off or across a
  limit: an end of a validity range in the record, or another value of the record whose name says
  that it is a limit. Entered values and limits have up to :data:`MAX_DIGITS` digits, without
  zeros at the end. Counts are exact.
"""

import contextlib
import math
import re
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from decimal import ROUND_HALF_EVEN, Decimal
from typing import Any, Final

from mrfoundry.assistant.call_log import LoggedNumber, ToolCallRecord
from mrfoundry.assistant.wording import PartName, Wording
from mrfoundry.core import units
from mrfoundry.core.validity import ValidityRange

DIGITS: Final = 3
MAX_DIGITS: Final = 6
_PLAIN_EXPONENTS: Final = range(-4, 7)
"""Powers of ten that are written out; others look like ``1.23e-7``."""

_ID_KEYS: Final = ("label", "id", "number")
"""Keys with the number that an item of a list gives itself."""
_PART_KEYS: Final[Mapping[str, str]] = {
    "analysis_number": "analysis",
    "zone": "zones",
    "zone_a": "zones",
    "zone_b": "zones",
}
"""Keys with the number of a part, and the key of that part in the wording."""
_ZONE_KEY: Final = "zone"
"""The only one of them that says where an item belongs: a neck joins two zones."""
_LIMIT_NAME_RE: Final = re.compile(
    r"(?:^|_)(?:limit|required|allowed|min|max|minimum|maximum)(?:_|$)"
)
_TEMPERATURE_RE: Final = re.compile(r"(?:^|_)temperature$")
_PERCENT_RE: Final = re.compile(r"(?:^|_)(?:fraction|yield|yield_ratio)$")
_VECTOR_RE: Final = re.compile(r"(?:^|_)(?:position|point|bounds|extent|spacing|mold_top)(?:_|$)")
_AXES: Final = ("x", "y", "z")

type _Unit = tuple[str, Callable[[float], float]]


def _same(value: float) -> float:
    return value


_DISPLAY_UNITS: Final[Mapping[str, _Unit]] = {
    "m": ("mm", units.m_to_mm),
    "m2": ("cm\u00b2", units.m2_to_cm2),
    "m3": ("cm\u00b3", units.m3_to_cm3),
    "m3/s": ("cm\u00b3/s", units.m3_to_cm3),
    "1": ("", _same),
}
"""By :func:`_unit_key`, the SI unit with the shortest name."""


@dataclass(frozen=True, slots=True)
class Entry:
    """A place in the output of a record, with the mappings and lists around it."""

    record: ToolCallRecord
    keys: tuple[str, ...]
    value: object
    around: tuple[tuple[str, object], ...]
    """The key and the value of every level above, from the outside to the inside."""

    @property
    def path(self) -> str:
        """The JSON Pointer of the entry."""
        return "".join(f"/{key.replace('~', '~0').replace('/', '~1')}" for key in self.keys)


def find_entry(record: ToolCallRecord, path: str) -> Entry | None:
    """Return the entry at a JSON Pointer in the output of ``record``, ``None`` without one."""
    if record.output is None or not path.startswith("/"):
        return None
    keys = tuple(key.replace("~1", "/").replace("~0", "~") for key in path[1:].split("/"))
    node: object = record.output.data
    around: list[tuple[str, object]] = []
    for key in keys:
        if isinstance(node, Mapping) and key in node:
            node = node[key]
        elif isinstance(node, tuple) and re.fullmatch(r"0|[1-9]\d{0,8}", key, re.ASCII):
            if int(key) >= len(node):
                return None
            node = node[int(key)]
        else:
            return None
        around.append((key, node))
    entry = Entry(record, keys, node, tuple(around[:-1]))
    return entry if entry.path == path else None


# ---------------------------------------------------------------------------
# Values
# ---------------------------------------------------------------------------


def _unit_key(unit: str) -> str:
    """Return the key of a unit in :data:`_DISPLAY_UNITS`: ``m^3/s`` is ``m3/s``."""
    exponents = units.si_unit_exponents(unit)
    return next((key for key in _DISPLAY_UNITS if units.si_unit_exponents(key) == exponents), unit)


def _display_unit(name: str, unit: str) -> _Unit:
    if unit == "1" and _PERCENT_RE.search(name):
        return "%", lambda value: value * 100
    if unit == "K" and _TEMPERATURE_RE.search(name):
        return "\u00b0C", units.k_to_degc
    key = _unit_key(unit)
    return _DISPLAY_UNITS.get(key, (unit, _same))


def _rounded(value: float, digits: int) -> Decimal:
    exact = Decimal(repr(value))
    if exact == 0:
        return Decimal(0)
    last = exact.adjusted() - digits + 1
    step = Decimal(1).scaleb(min(last, 0) if exact.adjusted() in _PLAIN_EXPONENTS else last)
    rounded = exact.quantize(step, rounding=ROUND_HALF_EVEN)
    if rounded.adjusted() > exact.adjusted() and step < 1:  # 9.996 is 10.0, not 10.00
        rounded = rounded.quantize(step.scaleb(1), rounding=ROUND_HALF_EVEN)
    return rounded


def _without_zeros(value: Decimal) -> Decimal:
    """Return 5 for 5.00, but 100 for 100."""
    return value.quantize(Decimal(1)) if value == value.to_integral_value() else value.normalize()


def _side(value: Decimal, limit: Decimal) -> int:
    return (value > limit) - (value < limit)


def _written(value: Decimal, wording: Wording) -> str:
    if value == 0:
        return "0"
    text = f"{value:f}" if value.adjusted() in _PLAIN_EXPONENTS else f"{value:e}"
    return text.replace(".", wording.decimal_mark).replace("-", "\u2212")


def write_value(
    value: float, unit: str, name: str, wording: Wording, limits: Sequence[float] | None = None
) -> str:
    """Write an SI value in its display unit, so that rounding crosses none of ``limits``.

    Without ``limits`` the value was entered or is a limit, and has all its digits.
    """
    symbol, convert = _display_unit(name, unit)
    if isinstance(value, int):
        rounded = Decimal(value)
    elif limits is None:
        shown = units.display_zero(convert(value))
        rounded = _without_zeros(_rounded(shown, MAX_DIGITS))
    else:
        shown = units.display_zero(convert(value))
        rounded = _rounded(shown, DIGITS)
        for digits in range(DIGITS, MAX_DIGITS + 1):
            rounded = _rounded(shown, digits)
            exact = [Decimal(repr(convert(limit))) for limit in limits]
            if all(_side(rounded, x) == _side(Decimal(repr(shown)), x) for x in exact):
                break
    gap = " " if symbol and (symbol != "%" or wording.has_space_before_percent) else ""
    return f"{_written(rounded, wording)}{gap}{symbol}"


def write_range(valid_range: ValidityRange, name: str, wording: Wording) -> str:
    """Write a validity range; an infinite end is left out."""
    low, high = (
        None if math.isinf(end) else write_value(end, valid_range.unit, name, wording)
        for end in (valid_range.min, valid_range.max)
    )
    if low is None:
        return wording.at_most.format(high)
    return wording.at_least.format(low) if high is None else wording.between.format(low, high)


def _limits(record: ToolCallRecord, number: LoggedNumber) -> list[float]:
    """Return the limits in ``record`` that the rounding of ``number`` may not cross."""
    assert record.output is not None
    numbers = record.output.numbers()
    ranges = [n.valid_range for n in numbers] + [w.valid_range for w in record.warnings]
    ends = [
        end for r in ranges if r is not None and r.unit == number.unit for end in (r.min, r.max)
    ]
    ends += [
        n.value
        for n in numbers
        if n.unit == number.unit
        and n.path != number.path
        and _LIMIT_NAME_RE.search(leaf_key(n.path))
    ]
    return [end for end in ends if math.isfinite(end)]


# ---------------------------------------------------------------------------
# Names
# ---------------------------------------------------------------------------


def leaf_key(path: str) -> str:
    """Return the last key of a path that is no list index."""
    return next((key for key in reversed(path.split("/")) if not key.isdigit()), "")


def is_vector(key: str) -> bool:
    """Return whether the list under a key holds the coordinates of one point or direction."""
    return _VECTOR_RE.search(key) is not None


def without_unit(key: str, unit: str | None) -> str:
    """Return a key without its unit suffix: ``modulus`` for ``modulus_m``."""
    if unit is None or unit == "1":
        return key
    with contextlib.suppress(ValueError):  # a unit without a suffix
        return key.removesuffix(f"_{units.si_unit_id_suffix(unit)}")
    return key


def quantity_name(key: str, unit: str | None, wording: Wording) -> str:
    """Return the name of the quantity under a key: ``modulus_m`` is the modulus."""
    name = without_unit(key, unit)
    return wording.quantities.get(name, name.replace("_", " "))


def _is_number(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _own_number(item: object, list_key: str) -> int | None:
    """Return the number that an item of the list under ``list_key`` gives itself."""
    if isinstance(item, Mapping):
        keys = [*_ID_KEYS, *([_ZONE_KEY] if _PART_KEYS[_ZONE_KEY] == list_key else [])]
        for key in keys:
            if _is_number(item.get(key)):
                return int(item[key])
    return None


def _part(key: str, wording: Wording) -> PartName:
    words = key.replace("_", " ")
    return wording.parts.get(key, PartName(words, wording.of_unknown_part.format(words)))


def _parts(entry: Entry, wording: Wording) -> Iterator[str]:
    """Yield the parts an entry belongs to, from the inside to the outside."""
    levels = entry.around
    for index in range(len(levels) - 1, -1, -1):
        key, node = levels[index]
        if isinstance(node, tuple):
            continue  # the item below names the list
        if index == 0 or not isinstance(levels[index - 1][1], tuple):
            yield _part(key, wording).of
            continue
        list_key = levels[index - 1][0]
        number = _own_number(node, list_key)
        yield f"{_part(list_key, wording).of} {int(key) + 1 if number is None else number}"
        if number is None and isinstance(node, Mapping) and _is_number(node.get(_ZONE_KEY)):
            # A hot spot has the number of its zone.
            yield f"{_part(_PART_KEYS[_ZONE_KEY], wording).of} {node[_ZONE_KEY]}"


def entry_name(
    entry: Entry, wording: Wording, unit: str | None = None, *, with_part: bool = True
) -> str:
    """Return the quantity of an entry with ``unit``, and the parts it belongs to."""
    *_, leaf = (key for key in entry.keys if not key.isdigit())
    name = quantity_name(leaf, unit, wording)
    if entry.keys[-1].isdigit():
        index = int(entry.keys[-1])
        name += f" {_AXES[index] if is_vector(leaf) and index < len(_AXES) else index + 1}"
    if not with_part:
        return name
    parts = [part for part in _parts(entry, wording) if part]
    if not parts and (of_tool := wording.of_tool.get(entry.record.tool_name)):
        parts = [of_tool]
    return " ".join([name, *parts])


def part_name(entry: Entry, wording: Wording) -> str | None:
    """Return ``zone 1`` when the entry is the number of a part, else ``None``."""
    if not _is_number(entry.value):
        return None
    leaf = entry.keys[-1]
    part = _PART_KEYS.get(leaf)
    if part is None and names_its_item(entry):
        part = entry.keys[-3]
    return None if part is None else f"{_part(part, wording).name} {entry.value}"


def names_its_item(entry: Entry) -> bool:
    """Return whether the entry is the number that an item of a list gives itself."""
    if len(entry.around) < 2 or not isinstance(entry.around[-2][1], tuple):
        return False
    list_key, item = entry.around[-2][0], entry.around[-1][1]
    is_own = entry.keys[-1] in _ID_KEYS or _PART_KEYS.get(entry.keys[-1]) == list_key
    return is_own and _own_number(item, list_key) == entry.value


def run_name(record: ToolCallRecord, records: Sequence[ToolCallRecord], wording: Wording) -> str:
    """Return the mark of one of several calls of a tool with different inputs, else ``""``."""

    def inputs(of: ToolCallRecord) -> Any:
        return None if of.inputs is None else of.inputs.model_dump(mode="json")["data"]

    same_tool = [r for r in records if r.tool_name == record.tool_name and r.output is not None]
    if all(inputs(other) == inputs(record) for other in same_tool):
        return ""
    number = next(index for index, other in enumerate(same_tool, 1) if other is record)
    tool = record.tool_name.replace("_", " ")
    given = [
        f"{quantity_name(leaf_key(n.path), n.unit, wording)}: "
        f"{write_value(n.value, n.unit, without_unit(leaf_key(n.path), n.unit), wording)}"
        for n in (() if record.inputs is None else record.inputs.numbers())
        if math.isfinite(n.value)
    ]
    return ", ".join([wording.run.format(tool=tool, number=number), *given])


def value_text(entry: Entry, number: LoggedNumber, wording: Wording) -> str:
    """Write the value of ``number``, which stands at ``entry``."""
    name = without_unit(leaf_key(entry.path), number.unit)
    limits = None if number.origin == "entered" else _limits(entry.record, number)
    return write_value(number.value, number.unit, name, wording, limits)
