"""Names one entry of the call log: ``modulus of zone 1: 16.2 mm``.

The phrase always names the quantity and the part. So a reference to the wrong entry shows a
true statement about something else, not a false value. Units and rounding are in
:mod:`mrfoundry.assistant.display_value`.
"""

import contextlib
import re
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from functools import cached_property, lru_cache
from itertools import pairwise
from typing import Any, Final

from mrfoundry.assistant.call_log import LoggedData, LoggedNumber, ToolCallRecord
from mrfoundry.assistant.display_value import Limit, is_finite, is_same_unit, write_value
from mrfoundry.assistant.wording import PartName, Wording
from mrfoundry.core import units

_ID_KEYS: Final = ("label", "id", "number")
"""Keys with the number that an item of a list gives itself."""
_PART_KEYS: Final[Mapping[str, str]] = {
    "analysis_number": "analysis",
    "ingate": "ingates",
    "zone": "zones",
    "zone_a": "zones",
    "zone_b": "zones",
}
"""Keys with the number of a part, and the key of that part in the wording."""
_JOINED_ZONES: Final = (("zone_a", "zone_b"), ("near_zone", "far_zone"))
_ANALYSIS_KEY: Final = "analysis_number"
_ZONE_KEY: Final = "zone"
"""The only one of them that says where an item belongs: a neck joins two zones."""
_ZONE_NUMBER_RE: Final = re.compile(r"(?:^|_)zones?$")
"""Fields with the number of a zone, or a list of them, such as ``riser_zone``."""
_NUMBERED_BY_ZONE: Final = (
    "zones",
    "hot_spots",
    "routes",
    "matched_zones",
    "coarse_only_hot_spots",
    "checked_routes",
)
"""Lists whose items have the number of their zone: each zone has one hot spot, and one route to
a riser at most."""

_OTHER_ID_RE: Final = re.compile(r"(?:^|_)(?:number|no|id|label|index)$")
"""Other keys with a number that an item gives itself. Its position must not be shown then."""
MAX_SHOWN_INPUTS: Final = 12
"""So many inputs tell one calculation from another."""

_LIMIT_WORD_RE: Final = re.compile(
    r"(?:^|_)(?:limit|required|allowed|permissible|critical|target|threshold|bound|min|max|minimum|"
    r"maximum|lower|upper)(?=_|$)"
)
_BOUNDS: Final = "bounds"
"""The smallest and the largest coordinates limit nothing."""
_VECTOR_RE: Final = re.compile(r"(?:^|_)(?:position|point|bounds|extent|spacing|mold_top)(?:_|$)")
_AXES: Final = ("x", "y", "z")


class UnclearPartError(ValueError):
    """An item gives itself a number or name that cannot be shown, so its part has no name."""


@dataclass(frozen=True, slots=True)
class Level:
    """One step on the way to an entry."""

    key: str
    is_index: bool
    """Whether the key counts the items of a list."""
    value: object


@dataclass(frozen=True, slots=True)
class Entry:
    """A place in the data of a call: the steps to it, the last one is the entry itself."""

    levels: tuple[Level, ...]
    number: LoggedNumber | None
    """The number there, ``None`` for anything else."""

    @property
    def value(self) -> object:
        """The value at the entry."""
        return self.levels[-1].value

    @property
    def path(self) -> str:
        """The JSON Pointer of the entry."""
        keys = (level.key.replace("~", "~0").replace("/", "~1") for level in self.levels)
        return "".join(f"/{key}" for key in keys)

    @property
    def item(self) -> tuple[str, ...]:
        """The keys of the mapping or list that holds the entry."""
        return tuple(level.key for level in self.levels[:-1])

    @property
    def field(self) -> tuple[str, ...]:
        """The keys with every index left empty: the same for all items of a list."""
        return tuple("" if level.is_index else level.key for level in self.levels)

    @property
    def key(self) -> str:
        """The last key that is no index."""
        return next((x.key for x in reversed(self.levels) if not x.is_index), "")

    @property
    def quantity(self) -> str:
        """The key without its unit suffix: ``modulus`` for ``modulus_m``."""
        return without_unit(self.key, None if self.number is None else self.number.unit)


class CallView:
    """One successful call, with what is needed to write its entries."""

    def __init__(self, record: ToolCallRecord) -> None:
        self.record = record
        self._shown_names: set[str] | None = None

    def field(self, field: tuple[str, ...]) -> Iterator[Entry]:
        """Yield all entries of the output with this :attr:`Entry.field`, also the empty ones."""
        assert self.record.output is not None
        for path in _statements(self.record.output.data):
            entry = self.entry(path)
            assert entry is not None
            if entry.field == field:
                yield entry

    def entry(self, path: str) -> Entry | None:
        """Return the entry at a JSON Pointer in the output, ``None`` without one."""
        assert self.record.output is not None
        return _entry(self.record.output, self._outputs, path)

    @cached_property
    def _outputs(self) -> dict[str, LoggedNumber]:
        return _by_path(self.record.output)

    @cached_property
    def _inputs(self) -> dict[str, LoggedNumber]:
        return _by_path(self.record.inputs)

    @cached_property
    def _range_ends(self) -> tuple[Limit, ...]:
        ranges = [n.valid_range for n in self._outputs.values()]
        ranges += [warning.valid_range for warning in self.record.warnings]
        ends = [Limit(x, r.unit, True) for r in ranges if r is not None for x in (r.min, r.max)]
        return tuple(dict.fromkeys(ends))

    @cached_property
    def _named(self) -> tuple[tuple[LoggedNumber, str, bool], ...]:
        """Every number with its name without the limit words, and whether it had any."""
        numbers = [*self._outputs.values(), *self._inputs.values()]
        return tuple(
            (number, bare, bare != name)
            for number in numbers
            for name in (without_unit(_last_name(number.path), number.unit),)
            for bare in (_LIMIT_WORD_RE.sub("", name).strip("_"),)
        )

    def limits(self, number: LoggedNumber) -> tuple[Limit, ...]:
        """Return what a reader may compare ``number`` with.

        These are the ends of the validity ranges of the call, the numbers whose name says that
        they are a limit, and for such a number the values that it limits.
        """
        name = without_unit(_last_name(number.path), number.unit)
        own = _LIMIT_WORD_RE.sub("", name).strip("_")
        others = [
            Limit(other.value, other.unit, other.origin != "computed")
            for other, bare, is_limit in self._named
            if other is not number
            and (is_limit or (own != name and bare == own))
            and bare != _BOUNDS
            and is_same_unit(other.unit, number.unit)
        ]
        return (*self._range_ends, *dict.fromkeys(others))

    def repeats_an_input(self, entry: Entry) -> bool:
        """Return whether a yes/no result has the key of an input: the model chose it."""

        def keys(node: object) -> Iterator[str]:
            if isinstance(node, Mapping):
                for key, value in node.items():
                    yield key
                    yield from keys(value)
            elif isinstance(node, tuple):
                for value in node:
                    yield from keys(value)

        return self.record.inputs is not None and entry.key in keys(self.record.inputs.data)

    def has_arguments(self, path: str) -> bool:
        """Return whether a list holds numbers that the model chose."""
        return any(
            number.origin == "argument" and other.startswith(f"{path}/")
            for other, number in self._outputs.items()
        )

    def unit_of_items(self, path: str) -> str | None:
        """Return the unit of the numbers in a list, ``None`` for other items."""
        number = self._outputs.get(f"{path}/0")
        return None if number is None else number.unit

    @cached_property
    def quantities(self) -> frozenset[str]:
        """The keys of all numbers of the call, with and without their units."""
        numbers = [*self._outputs.values(), *self._inputs.values()]
        keys = [(_last_name(number.path), number.unit) for number in numbers]
        return frozenset(name for key, unit in keys for name in (key, without_unit(key, unit)))

    def has_name(self, name: str, wording: Wording) -> bool:
        """Return whether a value of this call is shown under a name."""
        if self._shown_names is None:
            assert self.record.output is not None
            tool, names = self.record.tool_name, set()
            for path in _statements(self.record.output.data):
                entry = self.entry(path)
                assert entry is not None
                with contextlib.suppress(UnclearPartError):  # it is never shown
                    names.add(entry_name(entry, wording, tool))
                    if isinstance(entry.value, tuple):
                        names.add(count_name(entry, wording, tool, self.unit_of_items(path)) or "")
            self._shown_names = names
        return name in self._shown_names

    @cached_property
    def out_of_range(self) -> list[Entry]:
        """The numbers of the output outside their validity range."""
        paths = [path for path, n in self._outputs.items() if n.in_valid_range is False]
        return [entry for path in paths if (entry := self.entry(path)) is not None]

    @property
    def analysis_number(self) -> int | None:
        """The analysis that the result comes from, ``None`` for other calculations."""
        assert self.record.output is not None
        number = self.record.output.data.get(_ANALYSIS_KEY)
        return number if _is_number(number) else None

    def analysis_name(self, wording: Wording) -> str:
        """Return ``analysis 1``, or ``""`` for a calculation without an analysis."""
        number = self.analysis_number
        return "" if number is None else f"{_part('analysis', wording).name} {number}"

    def chosen_parts(self, wording: Wording) -> list[str]:
        """Return the parts that the call was made for: ``zone 3``."""
        if self.record.inputs is None:
            return []
        names = []
        for path in self._inputs:
            entry = _entry(self.record.inputs, self._inputs, path)
            assert entry is not None
            if entry.key in _PART_KEYS:
                names.append(part_name(entry, wording))
        return [name for name in names if name is not None]

    def result(self) -> Any:
        """Return the inputs and the output, to compare two calls."""
        return tuple(
            None if data is None else data.model_dump(mode="json")["data"]
            for data in (self.record.inputs, self.record.output)
        )

    def run_name(self, number: int, calls: "Sequence[CallView]", wording: Wording) -> str:
        """Return the mark of this call as the call ``number`` of its tool, with its inputs.

        ``calls`` are all calls of the tool. A text comes from a file or the model, so only the
        name of the input is shown, when its text is not that of the first call.
        """
        tool = tool_name(self.record, wording)
        given: list[tuple[bool, str]] = []
        for path in dict.fromkeys(path for call in (self, calls[0]) for path in call.input_paths):
            value, first = self.input_value(path), calls[0].input_value(path)
            is_same = all(call.input_value(path) == value for call in calls)
            source = self if path in self.input_paths else calls[0]
            name = source.input_name(path, wording)
            logged = self._inputs.get(path)
            if logged is not None and is_finite(logged.value):
                quantity = without_unit(_last_name(path), logged.unit)
                shown = write_value(logged.value, logged.unit, quantity, wording)
                given.append((is_same, f"{name}: {shown}"))
            elif isinstance(value, bool):
                given.append((is_same, f"{name}: {wording.yes if value else wording.no}"))
            elif value != first and (isinstance(value, str) or isinstance(first, str)):
                given.append((is_same, wording.other_text.format(name)))
        if len(given) > MAX_SHOWN_INPUTS:
            given.sort(key=lambda item: item[0])  # what differs between the calls comes first
            given = [*given[:MAX_SHOWN_INPUTS], (True, "\u2026")]
        return ", ".join([wording.run.format(tool=tool, number=number), *(x for _, x in given)])

    @cached_property
    def input_paths(self) -> tuple[str, ...]:
        """The JSON Pointers of all lists and single values of the inputs."""
        return () if self.record.inputs is None else tuple(_statements(self.record.inputs.data))

    def input_name(self, path: str, wording: Wording) -> str:
        """Return the name of the input at a JSON Pointer of :attr:`input_paths`."""
        assert self.record.inputs is not None
        entry = _entry(self.record.inputs, self._inputs, path)
        assert entry is not None
        try:
            return entry_name(entry, wording)
        except UnclearPartError:
            return entry_name(entry, wording, with_part=False)

    def input_value(self, path: str) -> object:
        """Return the input at a JSON Pointer, ``None`` without one."""
        if self.record.inputs is None:
            return None
        entry = _entry(self.record.inputs, self._inputs, path)
        return None if entry is None else entry.value


def _statements(node: object, path: str = "") -> Iterator[str]:
    """Yield the JSON Pointers of all lists and single values."""
    if isinstance(node, Mapping):
        for key, value in node.items():
            yield from _statements(value, f"{path}/{key.replace('~', '~0').replace('/', '~1')}")
        return
    yield path
    if isinstance(node, tuple):
        for index, value in enumerate(node):
            yield from _statements(value, f"{path}/{index}")


def _by_path(data: LoggedData | None) -> dict[str, LoggedNumber]:
    return {} if data is None else {number.path: number for number in data.numbers()}


def _last_name(path: str) -> str:
    return next((key for key in reversed(path.split("/")) if not key.isdigit()), "")


def _entry(data: LoggedData, numbers: Mapping[str, LoggedNumber], path: str) -> Entry | None:
    if not path.startswith("/"):
        return None
    node: object = data.data
    levels: list[Level] = []
    for part in path[1:].split("/"):
        key = part.replace("~1", "/").replace("~0", "~")
        if isinstance(node, Mapping) and key in node:
            node = node[key]
            levels.append(Level(key, False, node))
        elif (
            isinstance(node, tuple)
            and re.fullmatch(r"0|[1-9]\d{0,8}", key, re.ASCII)
            and int(key) < len(node)
        ):
            node = node[int(key)]
            levels.append(Level(key, True, node))
        else:
            return None
    return Entry(tuple(levels), numbers.get(path))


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


def tool_name(record: ToolCallRecord, wording: Wording) -> str:
    """Return the words for the tool of a call."""
    return wording.tools.get(record.tool_name, record.tool_name.replace("_", " "))


def quantity_name(name: str, wording: Wording) -> str:
    """Return the words for the name of a quantity without its unit."""
    return wording.quantities.get(name, name.replace("_", " "))


def _is_number(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


@dataclass(frozen=True, slots=True, eq=False)
class _List:
    """A list of a log, compared by identity: equal lists of a log can be long."""

    items: tuple[object, ...]
    key: str

    def __hash__(self) -> int:
        return hash((id(self.items), self.key))

    def __eq__(self, other: object) -> bool:
        return isinstance(other, _List) and self.items is other.items and self.key == other.key


def _own_key(items: object, index: int, list_key: str) -> str | None:
    """Return the key with the number that an item of the list ``list_key`` gives itself.

    Raises:
        UnclearPartError: if a position or that number could mean two items.
    """
    assert isinstance(items, tuple)
    keys = _own_keys(_List(items, list_key))
    if keys is None:
        raise UnclearPartError("the items have no clear numbers of their own")
    return keys[index]


@lru_cache(maxsize=64)
def _own_keys(items: _List) -> tuple[str | None, ...] | None:
    """Return the keys for all items, ``None`` when their numbers are not clear."""
    try:
        keys = tuple(_number_key(item, items.key) for item in items.items)
    except UnclearPartError:
        return None
    pairs = zip(items.items, keys, strict=True)
    numbers = [item[key] for item, key in pairs if key is not None and isinstance(item, Mapping)]
    return None if numbers and len(set(numbers)) != len(keys) else keys


def _number_key(item: object, list_key: str) -> str | None:
    if not isinstance(item, Mapping):
        return None
    keys = (*_ID_KEYS, _ZONE_KEY) if list_key in _NUMBERED_BY_ZONE else _ID_KEYS
    key = next((key for key in keys if item.get(key) is not None), None)
    if key is not None and not _is_number(item[key]):
        raise UnclearPartError(f"{key} is not a whole number")
    if key is None:
        singular = list_key.removesuffix("s")
        for other, value in item.items():
            is_id = isinstance(value, int | str)
            if is_id and (other == singular or _OTHER_ID_RE.search(other)):
                raise UnclearPartError(f"{other} may be the number of the item")
    return key


def _part(key: str, wording: Wording) -> PartName:
    words = key.replace("_", " ")
    return wording.parts.get(key, PartName(words, wording.of_unknown_part.format(words)))


def _parts(entry: Entry, wording: Wording) -> Iterator[str]:
    """Yield the parts an entry belongs to, from the inside to the outside."""
    levels = entry.levels
    for index in range(len(levels) - 2, -1, -1):
        level = levels[index]
        if not isinstance(level.value, Mapping):
            continue  # a list is named by its item
        if not level.is_index:
            yield _part(level.key, wording).of
            continue
        list_key = levels[index - 1].key if index else ""
        own = _own_key(levels[index - 1].value, int(level.key), list_key) if index else None
        number = int(level.key) + 1 if own is None else level.value[own]
        yield f"{_part(list_key, wording).of} {number}{_joined_zones(level.value, wording)}"
        if own is None and _is_number(level.value.get(_ZONE_KEY)):
            yield f"{_part(_PART_KEYS[_ZONE_KEY], wording).of} {level.value[_ZONE_KEY]}"


def _joined_zones(item: Mapping[str, object], wording: Wording) -> str:
    """Return the two zones that a neck joins: its number alone does not say where it is."""
    for keys in _JOINED_ZONES:
        zones = [zone for key in keys if isinstance(zone := item.get(key), int)]
        if len(zones) == len(keys):
            return f" {wording.joined_zones.format(*sorted(zones))}"
    return ""


def _place(entry: Entry, wording: Wording, tool_name: str) -> str:
    """Return the parts after the name of the quantity, with a space before them."""
    parts = [part for part in _parts(entry, wording) if part]
    if not parts and (of_tool := wording.of_tool.get(tool_name)):
        parts = [of_tool]
    return "".join(f" {part}" for part in parts)


def entry_name(
    entry: Entry, wording: Wording, tool_name: str = "", *, with_part: bool = True
) -> str:
    """Return the name of the quantity of an entry, and the parts it belongs to."""
    name = wording.quantities.get(entry.key, quantity_name(entry.quantity, wording))
    count = next((i for i, x in enumerate(reversed(entry.levels)) if not x.is_index), 0)
    indexes = [int(level.key) for level in entry.levels[len(entry.levels) - count :]]
    shown = [str(index + 1) for index in indexes]
    if indexes and is_vector(entry.key) and indexes[-1] < len(_AXES):
        shown[-1] = _AXES[indexes[-1]]
    name = " ".join([name, " / ".join(shown)]) if shown else name
    return name + _place(entry, wording, tool_name) if with_part else name


def count_name(entry: Entry, wording: Wording, tool_name: str, unit: str | None) -> str | None:
    """Return the name of the length of a list, ``None`` for coordinates and for no list.

    ``unit`` is that of the numbers in the list.
    """
    if not isinstance(entry.value, tuple) or is_vector(entry.key) or entry.levels[-1].is_index:
        return None
    counted = wording.counted.get(entry.key, without_unit(entry.key, unit).replace("_", " "))
    return wording.count.format(counted) + _place(entry, wording, tool_name)


def part_name(entry: Entry, wording: Wording) -> str | None:
    """Return ``zone 1`` when the entry is the number of a part, else ``None``."""
    if not _is_number(entry.value):
        return None
    part = _PART_KEYS.get(entry.key)
    if part is None and names_its_item(entry):
        part = entry.levels[-3].key
    return None if part is None else f"{_part(part, wording).name} {entry.value}"


def has_clear_parts(entry: Entry) -> bool:
    """Return whether every item on the way to an entry has a number that can be shown."""
    try:
        for outer, level in pairwise(entry.levels):
            if level.is_index and isinstance(level.value, Mapping):
                _own_key(outer.value, int(level.key), outer.key)
    except UnclearPartError:
        return False
    return True


def is_part_number(entry: Entry) -> bool:
    """Return whether the entry is the number of a part and no value."""
    key = next((level.key for level in reversed(entry.levels) if not level.is_index), "")
    return (
        entry.key in _PART_KEYS or _ZONE_NUMBER_RE.search(key) is not None or names_its_item(entry)
    )


def names_its_item(entry: Entry) -> bool:
    """Return whether the entry is the number that an item of a list gives itself."""
    if len(entry.levels) < 3 or not entry.levels[-2].is_index:
        return False
    list_level, item, level = entry.levels[-3:]
    return _own_key(list_level.value, int(item.key), list_level.key) == level.key
