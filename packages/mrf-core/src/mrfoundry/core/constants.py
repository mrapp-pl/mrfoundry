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

import hashlib
import math
import tomllib
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Any, Final, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from mrfoundry.core.units import is_si_unit
from mrfoundry.core.validity import Result, RuleWarning, ValidityRange, WarningCode

__all__ = [
    "BIBTEX_KEY_PATTERN",
    "TODO_SOURCE",
    "Confidence",
    "Constant",
    "ConstantsFile",
    "ConstantsFingerprint",
    "ConstantsLoadError",
    "ConstantsRegistry",
    "SourceRef",
    "constants_fingerprint",
    "load_constants",
    "load_constants_file",
]

TODO_SOURCE: Final = "TODO(source)"
"""Placeholder for a source that is not known yet (rule 4 in AGENTS.md)."""

_ID_PATTERN: Final = r"^[a-z][a-z0-9_]*$"
BIBTEX_KEY_PATTERN: Final = r"^[^\s,{}()]+$"
"""Regular expression a BibTeX key cited in mrFOUNDRY must match (no blanks, commas,
braces or parentheses, so ``TODO(source)`` is never a key)."""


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
    parts = []
    for item in error.errors():
        location = ".".join(str(part) for part in item["loc"])
        parts.append(f"{location}: {item['msg']}")
    return "; ".join(parts)


def load_constants_file(path: Path) -> tuple[Constant, ...]:
    """Load and validate one constants TOML file.

    Raises:
        ConstantsLoadError: if the file cannot be read, is not valid TOML, an entry fails the
            schema, or an id repeats inside the file.
    """
    try:
        with path.open("rb") as stream:
            raw: dict[str, Any] = tomllib.load(stream)
    except OSError as error:
        raise ConstantsLoadError(path, f"cannot read file: {error}") from error
    except tomllib.TOMLDecodeError as error:
        raise ConstantsLoadError(path, f"invalid TOML: {error}") from error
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
        ConstantsLoadError: if the directory does not exist, any file fails to load, or a
            constant id appears in more than one file.
    """
    if not directory.is_dir():
        raise ConstantsLoadError(directory, "constants directory does not exist")
    constants: dict[str, Constant] = {}
    origins: dict[str, Path] = {}
    for path in sorted(directory.glob("*.toml")):
        for constant in load_constants_file(path):
            if constant.id in constants:
                raise ConstantsLoadError(
                    path,
                    f"constant id {constant.id!r} is already defined in {origins[constant.id]}",
                )
            constants[constant.id] = constant
            origins[constant.id] = path
    return ConstantsRegistry(constants, origins)


@dataclass(frozen=True)
class ConstantsFingerprint:
    """SHA-256 of a constants directory (see :func:`constants_fingerprint`)."""

    sha256: str
    file_names: tuple[str, ...]


def constants_fingerprint(directory: Path) -> ConstantsFingerprint | None:
    """Return the SHA-256 of the ``*.toml`` files in ``directory``, or ``None`` if there are none.

    The hash covers the files themselves, so it also changes when only a source, a validity
    range or a description changes. The definition (documented in ``docs/report.md``):

    1. Take the ``*.toml`` files directly in ``directory`` (not recursive), sorted by file
       name (Unicode code point). ``.toml`` is matched case-sensitively, so ``A.TOML`` is
       ignored on every system.
    2. For each file, in that order, feed the SHA-256 with ``name`` (UTF-8), a ``0x00`` byte,
       the decimal byte count of ``content``, a ``0x00`` byte and ``content``. ``content`` is
       the file with every CRLF replaced by LF, so a checkout with Windows line endings gives
       the same hash.

    Raises:
        ConstantsLoadError: if the directory does not exist.
    """
    if not directory.is_dir():
        raise ConstantsLoadError(directory, "constants directory does not exist")
    paths = sorted(directory.glob("*.toml", case_sensitive=True), key=lambda path: path.name)
    if not paths:
        return None
    digest = hashlib.sha256()
    for path in paths:
        content = path.read_bytes().replace(b"\r\n", b"\n")
        digest.update(path.name.encode("utf-8") + b"\x00" + str(len(content)).encode("ascii"))
        digest.update(b"\x00" + content)
    return ConstantsFingerprint(digest.hexdigest(), tuple(path.name for path in paths))
