"""Sourced constants: the schema of ``data/constants/*.toml`` and a typed loader.

Every physical or material constant used by mrFOUNDRY lives in ``data/constants/*.toml``
(rule 2 in AGENTS.md) with an SI unit, a source (BibTeX key and page), a validity range and a
confidence level. A constant whose source is not known yet has ``source = "TODO(source)"``
(rule 4): it loads, but it is flagged and every result that uses it carries a warning.

File format (one or more ``[[constants]]`` tables per file)::

    [[constants]]
    id = "example_length_m"
    value = 0.5
    unit = "m"
    description = "What the constant is and where it applies."
    confidence = "medium"            # high | medium | low
    source = { bibtex_key = "Author2001", page = "123" }
    valid_range = { min = 0.0, max = 1.0, unit = "m" }
"""

import math
import tomllib
from collections.abc import Iterator, Mapping
from enum import StrEnum
from pathlib import Path
from typing import Any, Final, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from mrfoundry.core.path_checks import (
    PathReadError,
    directory_problem,
    list_directory,
    missing_directory_message,
)
from mrfoundry.core.units import is_si_unit
from mrfoundry.core.validity import Result, RuleWarning, ValidityRange, WarningCode

__all__ = [
    "BIBTEX_KEY_PATTERN",
    "TODO_SOURCE",
    "Confidence",
    "Constant",
    "ConstantsFile",
    "ConstantsLoadError",
    "ConstantsRegistry",
    "SourceRef",
    "is_placeholder_key",
    "load_constants",
    "load_constants_file",
    "missing_directory_message",
]

TODO_SOURCE: Final = "TODO(source)"
"""Placeholder for a source that is not known yet (rule 4 in AGENTS.md)."""

_ID_PATTERN: Final = r"^[a-z][a-z0-9_]*$"
BIBTEX_KEY_PATTERN: Final = r"^[^\s,{}()]+$"
"""Regular expression a BibTeX key cited in mrFOUNDRY must match (no blanks, commas,
braces or parentheses, so ``TODO(source)`` is never a key)."""

_PLACEHOLDER_WORDS: Final = frozenset({"todo", "tbd", "unknown"})


def is_placeholder_key(key: str) -> bool:
    """Whether ``key`` only says that there is no source.

    These are the words "TODO", "TBD" and "unknown" in any case, also between punctuation marks
    ("unknown?"), and a key without a letter or digit ("?", "-"). Such a key passes
    :data:`BIBTEX_KEY_PATTERN`, so it has to be refused or left out separately (issue #246). A key
    that only contains such a word ("unknown2020") is a key. A text with :data:`TODO_SOURCE` in it
    has no source either.
    """
    if TODO_SOURCE in key:
        return True
    start = next((n for n, char in enumerate(key) if char.isalnum()), None)
    if start is None:
        return True
    end = next(n for n in range(len(key), 0, -1) if key[n - 1].isalnum())
    return key[start:end].casefold() in _PLACEHOLDER_WORDS


class Confidence(StrEnum):
    """How much a constant can be trusted for engineering decisions."""

    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"


class SourceRef(BaseModel):
    """A citation: a key in ``docs/theory/refs.bib`` and a page (or page range, table)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    bibtex_key: str = Field(pattern=BIBTEX_KEY_PATTERN)
    page: str = Field(min_length=1)

    @field_validator("page", mode="before")
    @classmethod
    def _page_to_str(cls, page: object) -> object:
        if isinstance(page, int) and not isinstance(page, bool):
            return str(page)
        return page

    @field_validator("bibtex_key")
    @classmethod
    def _not_todo(cls, key: str) -> str:
        if TODO_SOURCE in key:
            raise ValueError(f'write source = "{TODO_SOURCE}" instead of a placeholder key')
        return key

    @field_validator("page")
    @classmethod
    def _page_not_blank(cls, page: str) -> str:
        if not page.strip():
            raise ValueError("page must not be blank")
        if TODO_SOURCE in page:
            raise ValueError(f'write source = "{TODO_SOURCE}" instead of a placeholder page')
        return page


class Constant(BaseModel):
    """One constant from ``data/constants/*.toml``."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str = Field(pattern=_ID_PATTERN)
    value: float
    unit: str
    description: str = Field(min_length=1)
    confidence: Confidence
    source: SourceRef | Literal["TODO(source)"]
    valid_range: ValidityRange

    @field_validator("value", mode="before")
    @classmethod
    def _value_is_number(cls, value: object) -> object:
        if isinstance(value, bool) or not isinstance(value, int | float):
            raise ValueError("value must be a number")
        return value

    @field_validator("value")
    @classmethod
    def _value_finite(cls, value: float) -> float:
        if not math.isfinite(value):
            raise ValueError("value must be finite")
        return value

    @field_validator("unit")
    @classmethod
    def _si_unit(cls, unit: str) -> str:
        if not is_si_unit(unit):
            raise ValueError(f"unit {unit!r} is not an SI unit (rule 1 in AGENTS.md)")
        return unit

    @field_validator("description")
    @classmethod
    def _description_not_blank(cls, description: str) -> str:
        if not description.strip():
            raise ValueError("description must not be blank")
        return description

    @model_validator(mode="after")
    def _consistent_range(self) -> Self:
        if self.valid_range.unit != self.unit:
            raise ValueError(
                f"valid_range unit {self.valid_range.unit!r} differs from unit {self.unit!r}"
            )
        if not self.valid_range.contains(self.value):
            raise ValueError(
                f"value {self.value} is outside its own valid_range "
                f"[{self.valid_range.min}, {self.valid_range.max}] {self.unit}"
            )
        return self

    @property
    def needs_source(self) -> bool:
        """Whether the source is still ``TODO(source)``."""
        return not isinstance(self.source, SourceRef)

    @property
    def source_keys(self) -> tuple[str, ...]:
        """BibTeX keys this constant cites (empty when the source is ``TODO(source)``)."""
        return (self.source.bibtex_key,) if isinstance(self.source, SourceRef) else ()

    def as_result(self) -> Result[float]:
        """Return the value as a :class:`Result`, with a warning when the source is missing."""
        warnings: tuple[RuleWarning, ...] = ()
        if self.needs_source:
            warnings = (
                RuleWarning(
                    code=WarningCode.MISSING_SOURCE,
                    quantity=self.id,
                    value=self.value,
                    valid_range=self.valid_range,
                    message=f"constant {self.id} has no source yet ({TODO_SOURCE})",
                ),
            )
        return Result[float](
            value=self.value, unit=self.unit, warnings=warnings, source_keys=self.source_keys
        )


class ConstantsFile(BaseModel):
    """The top level of one ``data/constants/*.toml`` file."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    constants: tuple[Constant, ...] = Field(min_length=1)


class ConstantsLoadError(Exception):
    """A constants file cannot be read, parsed or validated, or ids collide."""

    def __init__(self, path: Path, message: str) -> None:
        super().__init__(f"{path}: {message}")
        self.path = path
        self.message = message


def _format_validation_error(error: ValidationError) -> str:
    items = error.errors()
    # Pydantic drops an invalid entry before it checks that ``constants`` is not empty, so a
    # file whose entries are all invalid also got "Tuple should have at least 1 item after
    # validation, not 0" (finding 7 of #247). That message is kept only for a file that really
    # has no entries.
    entry_errors = any(len(item["loc"]) > 1 and item["loc"][0] == "constants" for item in items)
    parts = []
    for item in items:
        if entry_errors and item["type"] == "too_short" and item["loc"] == ("constants",):
            continue
        location = ".".join(str(part) for part in item["loc"])
        parts.append(f"{location}: {item['msg']}")
    return "; ".join(parts)


def load_constants_file(path: Path) -> tuple[Constant, ...]:
    """Load and validate one constants TOML file.

    The file must be UTF-8 without a byte order mark, as TOML requires. It is read by
    :func:`mrfoundry.core.tomlfile.read_toml_text`, like the materials and foundry profile
    files, so each problem gets the same message in every loader. A byte order mark is
    rejected with its own message rather than accepted: ``tomllib`` and other TOML tools
    reject it too, so a file this loader accepted could still fail everywhere else.

    Raises:
        ConstantsLoadError: if the file cannot be read, is not valid UTF-8, starts with a UTF-8
            byte order mark, is not valid TOML, holds an integer with more digits than Python
            converts, an entry fails the schema, or an id repeats inside the file.
    """
    # A local import leaves the module's import block as it is (another open change edits it).
    # tomlfile imports nothing of mrFOUNDRY, so the import can move to the top later.
    from mrfoundry.core.tomlfile import (
        NESTED_TOO_DEEPLY_MESSAGE,
        invalid_value_message,
        read_toml_text,
    )

    text = read_toml_text(path, ConstantsLoadError)
    try:
        raw: dict[str, Any] = tomllib.loads(text)
    except tomllib.TOMLDecodeError as error:
        raise ConstantsLoadError(path, f"invalid TOML: {error}") from error
    except ValueError as error:  # after TOMLDecodeError, which is a ValueError too
        raise ConstantsLoadError(path, invalid_value_message(error)) from error
    except RecursionError as error:
        raise ConstantsLoadError(path, NESTED_TOO_DEEPLY_MESSAGE) from error
    try:
        parsed = ConstantsFile.model_validate(raw)
    except ValidationError as error:
        raise ConstantsLoadError(path, _format_validation_error(error)) from error
    seen: set[str] = set()
    for constant in parsed.constants:
        if constant.id in seen:
            raise ConstantsLoadError(path, f"duplicate constant id {constant.id!r}")
        seen.add(constant.id)
    return parsed.constants


class ConstantsRegistry(Mapping[str, Constant]):
    """Read-only mapping from constant id to :class:`Constant`, with the file of each id."""

    def __init__(self, constants: Mapping[str, Constant], origins: Mapping[str, Path]) -> None:
        self._constants = dict(constants)
        self._origins = dict(origins)

    def __getitem__(self, constant_id: str) -> Constant:
        return self._constants[constant_id]

    def __iter__(self) -> Iterator[str]:
        return iter(self._constants)

    def __len__(self) -> int:
        return len(self._constants)

    def origin(self, constant_id: str) -> Path:
        """Return the file the constant was loaded from."""
        return self._origins[constant_id]

    def needing_source(self) -> tuple[Constant, ...]:
        """Return the constants whose source is still ``TODO(source)``."""
        return tuple(constant for constant in self._constants.values() if constant.needs_source)


def load_constants(directory: Path) -> ConstantsRegistry:
    """Load every ``*.toml`` file in ``directory`` (not recursive), in file name order.

    Raises:
        ConstantsLoadError: if the directory does not exist, is not a directory or cannot be
            checked or listed, any file fails to load, or a constant id appears in more than
            one file.
    """
    problem = directory_problem(directory, "constants")
    if problem is not None:
        raise ConstantsLoadError(directory, problem)
    try:
        entries = list_directory(directory)
    except PathReadError as error:
        raise ConstantsLoadError(error.path, error.message) from error
    constants: dict[str, Constant] = {}
    origins: dict[str, Path] = {}
    for path in entries:
        if not path.match("*.toml"):  # like Path.glob, ignores case on Windows only
            continue
        for constant in load_constants_file(path):
            if constant.id in constants:
                raise ConstantsLoadError(
                    path,
                    f"constant id {constant.id!r} is already defined in {origins[constant.id]}",
                )
            constants[constant.id] = constant
            origins[constant.id] = path
    return ConstantsRegistry(constants, origins)
