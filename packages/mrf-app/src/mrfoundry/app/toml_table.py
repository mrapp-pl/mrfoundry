"""Typed access to the tables of a TOML input file, key by key.

The readers of the input files (:mod:`mrfoundry.app.gating_input_file`,
:mod:`mrfoundry.app.solidification_input_file`) share :class:`TomlTable`. Every error names the
file and the whole key, with the entries of a list counted from 1, as in ``ingates[2].point_m``.
The error is of the class that the reader gives, a subclass of :class:`TomlFileError`. This module
does not import Qt.
"""

from __future__ import annotations

import math
import re
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Final

from mrfoundry.core.constants import BIBTEX_KEY_PATTERN, TODO_SOURCE
from mrfoundry.workflow import SourcedValue

__all__ = ["TomlFileError", "TomlTable"]

_KEY_RE: Final = re.compile(BIBTEX_KEY_PATTERN)
_BARE_TOML_KEY_RE: Final = re.compile(r"[A-Za-z0-9_-]+")

_TOML_TYPE_NAMES: Final[Mapping[type, str]] = {
    bool: "a boolean",
    int: "a whole number",
    float: "a decimal number",
    str: "a string",
    list: "an array",
    dict: "a table",
}
"""What a value of the file is called in a message; every other TOML type is a date or a time."""


class TomlFileError(Exception):
    """An input file cannot be read or written, or a value in it is missing or not valid.

    Attributes:
        path: The file.
        message: The problem without the file name. It names the key, unless the file could not
            be read at all or is not valid TOML.
    """

    def __init__(self, path: Path, message: str) -> None:
        super().__init__(f"{path}: {message}")
        self.path = path
        self.message = message


class TomlTable:
    """One table of the file, read key by key; every error names the file and the whole key."""

    def __init__(
        self,
        path: Path,
        name: str,
        values: Mapping[str, object],
        error_type: type[TomlFileError],
    ) -> None:
        self._path = path
        self._name = name
        self._values = values
        self._error_type = error_type

    def error(self, key: str | None, problem: str) -> TomlFileError:
        """The error for ``key`` of this table, or for the table itself with ``None``."""
        return self._error_type(self._path, f"{self._full_name(key)}: {problem}")

    def _full_name(self, key: str | None) -> str:
        return ".".join(part for part in (self._name, key) if part)

    def only_keys(self, *known: str) -> None:
        """Raise for the first key of the table that is not in ``known``."""
        for key in self._values:
            if key not in known:
                shown = key if _BARE_TOML_KEY_RE.fullmatch(key) else repr(key)
                raise self.error(shown, f"unknown key; the keys here are {', '.join(known)}")

    def has(self, key: str) -> bool:
        return key in self._values

    def _get(self, key: str) -> object:
        if key not in self._values:
            raise self.error(key, "missing")
        return self._values[key]

    def _wrong_type(self, key: str, value: object, expected: str) -> TomlFileError:
        found = _TOML_TYPE_NAMES.get(type(value), "a date or a time")
        return self.error(key, f"must be {expected}, not {found}")

    def _as_number(self, key: str, value: object) -> float:
        # A bool is an int in Python, but not a number in TOML.
        if isinstance(value, bool) or not isinstance(value, int | float):
            raise self._wrong_type(key, value, "a number")
        try:
            number = float(value)
        except OverflowError:  # an integer; it can have too many digits to be shown
            raise self.error(key, "is too large for a number") from None
        if not math.isfinite(number):
            raise self.error(key, f"must be a finite number, not {number}")
        return number

    def number(self, key: str) -> float:
        return self._as_number(key, self._get(key))

    def whole_number(self, key: str) -> int:
        value = self._get(key)
        if isinstance(value, bool) or not isinstance(value, int):
            raise self._wrong_type(key, value, "a whole number")
        return value

    def boolean(self, key: str) -> bool:
        value = self._get(key)
        if not isinstance(value, bool):
            raise self._wrong_type(key, value, "true or false")
        return value

    def _array(self, key: str, content: str) -> list[object]:
        value = self._get(key)
        if not isinstance(value, list):
            raise self._wrong_type(key, value, f"an array of {content}")
        return value

    def numbers(self, key: str) -> tuple[float, ...]:
        return tuple(
            self._as_number(f"{key}[{number}]", item)
            for number, item in enumerate(self._array(key, "numbers"), start=1)
        )

    def is_array(self, key: str) -> bool:
        """Whether the value of ``key`` is an array, for a key that takes a number or an array."""
        return isinstance(self._values.get(key), list)

    def number_pairs(self, key: str) -> tuple[tuple[float, float], ...]:
        """An array of arrays with two numbers each."""
        pairs = []
        for number, item in enumerate(self._array(key, "pairs of numbers"), start=1):
            name = f"{key}[{number}]"
            if not isinstance(item, list):
                raise self._wrong_type(name, item, "an array of 2 numbers")
            if len(item) != 2:
                raise self.error(name, f"must have 2 numbers, not {len(item)}")
            low, high = (
                self._as_number(f"{name}[{place}]", value)
                for place, value in enumerate(item, start=1)
            )
            pairs.append((low, high))
        return tuple(pairs)

    def three_numbers(self, key: str) -> tuple[float, float, float]:
        values = self.numbers(key)
        if len(values) != 3:
            raise self.error(key, f"must have 3 numbers, not {len(values)}")
        return values[0], values[1], values[2]

    def choice(self, key: str, choices: Sequence[str]) -> str:
        value = self._get(key)
        if not isinstance(value, str):
            raise self._wrong_type(key, value, "a string")
        if value not in choices:
            raise self.error(key, f"must be one of {', '.join(choices)}, not {value!r}")
        return value

    def text(self, key: str) -> str:
        """A string that is not blank."""
        value = self._get(key)
        if not isinstance(value, str):
            raise self._wrong_type(key, value, "a string")
        if not value.strip():
            raise self.error(key, "must not be empty")
        return value

    def _as_table(self, key: str, value: object) -> TomlTable:
        if not isinstance(value, dict):
            raise self._wrong_type(key, value, "a table")
        return TomlTable(self._path, self._full_name(key), value, self._error_type)

    def table(self, key: str) -> TomlTable:
        return self._as_table(key, self._get(key))

    def tables(self, key: str) -> tuple[TomlTable, ...]:
        return tuple(
            self._as_table(f"{key}[{number}]", item)
            for number, item in enumerate(self._array(key, "tables"), start=1)
        )

    def sourced_value(self, key: str) -> SourcedValue:
        table = self.table(key)
        table.only_keys("value", "source_keys")
        return SourcedValue(table.number("value"), table.source_keys())

    def source_keys(self) -> tuple[str, ...]:
        """The ``source_keys`` of this table; ``()`` when they are left out."""
        if not self.has("source_keys"):
            return ()
        keys = []
        for number, item in enumerate(self._array("source_keys", "strings"), start=1):
            name = f"source_keys[{number}]"
            keys.append(
                self._as_source_key(name, item, f"leave source_keys empty instead of {TODO_SOURCE}")
            )
        return tuple(keys)

    def source_key(self, key: str) -> str:
        """One source key, for a value that has a single source."""
        return self._as_source_key(key, self._get(key), f"leave {key} out instead of {TODO_SOURCE}")

    def _as_source_key(self, name: str, item: object, no_todo: str) -> str:
        if not isinstance(item, str):
            raise self._wrong_type(name, item, "a string")
        if TODO_SOURCE in item:
            raise self.error(name, no_todo)
        if _KEY_RE.fullmatch(item) is None:
            raise self.error(name, f"{item!r} is not a valid source key")
        return item
