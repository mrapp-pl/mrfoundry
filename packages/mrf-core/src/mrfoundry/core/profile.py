"""Foundry profile (ADR 0017): process data, catalogs and protected tables of one foundry.

A foundry profile is a directory passed explicitly by the caller (never found on a search path),
so a project can never pick up another foundry's data by accident::

    <profile>/
      profile.toml            manifest (id, name, schema_version, revision, status, ...)
      refs.bib                optional: the profile's own references (vendor documents, ...)
      process/*.toml          parameters, gating ratio presets, tables, and the records of
                              ladles, basins, mold types and pour time methods
      measurements/*.toml     measured pours (records)
      catalogs/sleeves/*.toml, catalogs/filters/*.toml, catalogs/chills/*.toml   catalog records
      protected/*.toml        graded and linear tables from purchased standards (licensee only)
      materials/*.toml        the ADR 0010 user/foundry layer, loaded by mrfoundry.core.materials

Data files hold five entry kinds: ``[[parameters]]`` (a scalar with unit, validity range and
``applies_to``), ``[[presets]]`` (gating ratio presets, ADR 0016), ``[[records]]`` (typed per
``kind``, unit-suffixed fields), ``[[tables]]`` (piecewise-linear, never extrapolated) and, only in
``protected/``, ``[[graded_tables]]`` (grade and half-open dimension range, never interpolated).
Each has an origin, its metadata and a confidence in its ceiling (ADR 0010 sec. 3, ADR 0017 sec. 2).

:class:`ProfileResolver` resolves a parameter for a query in the order of ADR 0017 section 4:
project override, then this profile, then the public layer (``data/constants``), then nothing.
A profile value reaches a rule with the source key ``profile:<id>@r<revision>#<entry id>``.
This module uses pydantic and the standard library only. Every value is SI (rule 1).
"""

import datetime
import hashlib
import json
import math
import re
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path, PurePosixPath
from typing import Annotated, Any, ClassVar, Final, Literal, Self, cast, get_args

from pydantic import (
    AfterValidator,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    Strict,
    ValidationError,
    field_validator,
    model_validator,
)

from mrfoundry.core import path_checks
from mrfoundry.core.bibtex import (
    BIBTEX_READ_ERRORS,
    bibtex_problem_message,
    bibtex_read_message,
    bibtex_without_comments,
    parse_bibtex,
)
from mrfoundry.core.constants import (
    TODO_SOURCE,
    Confidence,
    Constant,
    SourceRef,
)
from mrfoundry.core.materials import (
    CONFIDENCE_CEILINGS,
    AlloyFamily,
    MaterialKind,
    MaterialLoadError,
    MaterialRegistry,
    Origin,
    confidence_exceeds,
    load_materials,
    material_files,
    missing_metadata,
)
from mrfoundry.core.tables import PiecewiseLinearTable
from mrfoundry.core.tomlfile import invalid_value_message, load_toml_file
from mrfoundry.core.units import is_si_unit, si_unit_exponents
from mrfoundry.core.validity import Result, RuleWarning, ValidityRange, WarningCode

__all__ = [
    "APPLIES_TO_KEYS",
    "INPUT_QUANTITIES",
    "MANIFEST_FILE",
    "MATERIALS_DIR",
    "POUR_TIME_UNIT",
    "PROFILE_ORIGINS",
    "PROFILE_SCHEMA_VERSIONS",
    "REFS_FILE",
    "RESERVED_APPLIES_TO_KEYS",
    "SECTIONS",
    "SQRT_MASS_COEFFICIENT_UNIT",
    "AppliesTo",
    "BasinRecord",
    "ChangelogEntry",
    "ChillRecord",
    "Conflict",
    "DatasetRef",
    "EffectiveHeadMethod",
    "FilterRecord",
    "GradedRow",
    "GradedTable",
    "LadleRecord",
    "Manifest",
    "MassRange",
    "MoldRecord",
    "Parameter",
    "PourRecord",
    "PourTimeMethodRecord",
    "Preset",
    "Profile",
    "ProfileFile",
    "ProfileLoadError",
    "ProfileQuery",
    "ProfileResolutionError",
    "ProfileResolver",
    "ProfileTable",
    "ProjectOverride",
    "Record",
    "ResolutionLayer",
    "Resolved",
    "Section",
    "SleeveRecord",
    "Spread",
    "applies_to_conflicts",
    "canonical_bibtex",
    "canonical_file_hash",
    "canonical_json",
    "choke_element",
    "load_manifest",
    "load_profile",
    "pour_time_method_mismatches",
    "profile_content_hash",
    "profile_data_files",
    "profile_source_key",
    "read_profile_file",
    "read_profile_refs",
    "unexpected_profile_paths",
]

# ---------------------------------------------------------------------------
# Vocabularies (ADR 0016 and ADR 0017). Plain literals: the gating enums live in mrf-rules.
# ---------------------------------------------------------------------------

MoldClass = Literal["sand", "permanent"]
"""Mold class of ADR 0016 (the choke formula is stated for sand molds)."""

SystemType = Literal["unpressurized", "pressurized", "naturally_pressurized"]
"""Gating system type of ADR 0016."""

FilterUse = Literal["required", "none"]
"""Whether a filter is used. In ``applies_to``, ``"any"`` is the same as leaving the key out."""

MassBasis = Literal["casting", "gross_poured"]
"""Which mass s (ADR 0016), a ``mass_range_kg`` or a mass ``input_domain`` refers to."""

EffectiveHeadMethod = Literal["two_heights", "fill_profile", "other"]
"""How an effective head H_eff was obtained: ``two_heights`` is H - P^2/(2*C), ``fill_profile``
the head from the real shape of the casting (``mrfoundry.rules.fill_profile``), ``other`` any other
method, which it does not name: two values with ``other`` need not share one method."""

ProfileStatus = Literal["draft", "released"]
"""Released: the content hash must match. Draft: each value resolved with the profile warns."""

ChokeElement = Literal["sprue_bottom", "runner", "ingate"]
"""The element of a gating ratio ``[sprue_bottom, runner, ingate]`` that is the choke."""

PROFILE_SCHEMA_VERSIONS: Final = frozenset({1})
"""Manifest ``schema_version`` values this code understands; any other is rejected."""

MANIFEST_FILE: Final = "profile.toml"
REFS_FILE: Final = "refs.bib"
MATERIALS_DIR: Final = "materials"

POUR_TIME_UNIT: Final = "s"
"""Unit of a pour time, e.g. the values of a ``chart`` method's mass-time table."""

SQRT_MASS_COEFFICIENT_UNIT: Final = "s/kg^0.5"
"""Unit of the pour time coefficient s in tau = s * sqrt(m); such a parameter needs
``mass_basis``. Code recognizes s by this text, so a parameter or project override in another
spelling of the unit (``s*kg^-0.5``) is refused."""

APPLIES_TO_KEYS: Final = (
    "alloy_id",
    "alloy_family",
    "mold_type",
    "mold",
    "system",
    "filter",
    "mass_range_kg",
)
"""The closed list of ``applies_to`` keys (ADR 0017 section 4)."""

RESERVED_APPLIES_TO_KEYS: Final = ("thickness_range_m",)
"""Keys reserved until a local thickness measure is decided (ADR 0017 open question 7)."""

INPUT_QUANTITIES: Final[Mapping[str, str]] = {
    "mass_kg": "kg",
    "h_eff_m": "m",
    "pouring_temperature_k": "K",
}
"""Query inputs an ``input_domain`` or a table may refer to, with their SI units.

``mass_kg`` is also what ``mass_range_kg`` in ``applies_to`` is matched against. The mass basis
(casting or gross poured) is stated by the entry in ``mass_basis`` and checked against the
query's. New quantities are added by PR.
"""

PROFILE_ORIGINS: Final = frozenset(
    {
        Origin.FOUNDRY_MEASUREMENT,
        Origin.LITERATURE,
        Origin.DEFAULT,
        Origin.FOUNDRY_CALIBRATION,
        Origin.VENDOR_DOCUMENT,
        Origin.FOUNDRY_PRACTICE,
    }
)
"""Origins a profile entry may have. ``lab_measurement`` and ``calphad`` describe material
properties and belong in ``materials/``; ``foundry_calibration`` is accepted on parameters only."""

_ID_PATTERN: Final = r"^[a-z][a-z0-9_]*$"
_DATE_PATTERN: Final = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")
_POUR_TIME_METHOD_PATTERN: Final = r"^(sqrt_mass|chart|manual|handbook_[a-z0-9_]+)$"
_SHA256_PATTERN: Final = r"^[0-9a-f]{64}$"

# ---------------------------------------------------------------------------
# Field types
# ---------------------------------------------------------------------------


def _strict_number(value: object) -> object:
    """Reject anything but a TOML integer or float (no ``true`` as 1.0, no ``"5"`` as 5.0)."""
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise ValueError(f"must be a number, not {value!r}")
    return value


def _finite(value: float) -> float:
    if not math.isfinite(value):
        raise ValueError("must be a finite number")
    return value


def _positive(value: float) -> float:
    if not value > 0.0:
        raise ValueError(f"must be above 0, not {value}")
    return value


def _non_negative(value: float) -> float:
    if not value >= 0.0:
        raise ValueError(f"must not be negative, not {value}")
    return value


def _not_blank(value: str) -> str:
    if not value.strip():
        raise ValueError("must not be blank")
    return value


def _si_unit(unit: str) -> str:
    if not is_si_unit(unit):
        raise ValueError(f"unit {unit!r} is not an SI unit (rule 1 in AGENTS.md)")
    return unit


_S_EXPONENTS: Final = si_unit_exponents(SQRT_MASS_COEFFICIENT_UNIT)


def _one_spelling_of_s(unit: str) -> str:
    """Refuse s and kg written in another way than ``s/kg^0.5``: the checks of s compare text and
    would skip it. An equal unit in other symbols (``1/(Hz*kg^0.5)``) is not recognized."""
    if unit != SQRT_MASS_COEFFICIENT_UNIT and si_unit_exponents(unit) == _S_EXPONENTS:
        raise ValueError(
            f"unit {unit!r} is {SQRT_MASS_COEFFICIENT_UNIT!r} in another spelling; "
            f"write it as {SQRT_MASS_COEFFICIENT_UNIT!r}"
        )
    return unit


def _date_from_toml(value: object) -> object:
    # A TOML local date (date = 2026-01-31) arrives as datetime.date; keep the ISO string.
    if isinstance(value, datetime.datetime):
        raise ValueError("must be a calendar date (YYYY-MM-DD), not a date and time")
    if isinstance(value, datetime.date):
        return value.isoformat()
    return value


def _iso_date(value: str) -> str:
    valid = _DATE_PATTERN.match(value) is not None
    if valid:
        try:
            datetime.date.fromisoformat(value)
        except ValueError:
            valid = False
    if not valid:
        raise ValueError(f"{value!r} is not an ISO 8601 calendar date (YYYY-MM-DD)")
    return value


Number = Annotated[float, BeforeValidator(_strict_number), AfterValidator(_finite)]
PositiveNumber = Annotated[
    float, BeforeValidator(_strict_number), AfterValidator(_finite), AfterValidator(_positive)
]
NonNegativeNumber = Annotated[
    float, BeforeValidator(_strict_number), AfterValidator(_finite), AfterValidator(_non_negative)
]
Text = Annotated[str, AfterValidator(_not_blank)]
SiUnit = Annotated[str, AfterValidator(_si_unit)]
ValueUnit = Annotated[SiUnit, AfterValidator(_one_spelling_of_s)]
IsoDate = Annotated[str, BeforeValidator(_date_from_toml), AfterValidator(_iso_date)]
EntryId = Annotated[str, Field(pattern=_ID_PATTERN)]
Count = Annotated[int, Strict()]


class _Model(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


def _bounds_are_numbers(value: object) -> object:
    if isinstance(value, Mapping):
        for bound in ("min", "max"):
            if bound in value:
                _strict_number(value[bound])
    return value


def _with_unit(value: object, unit: str, name: str) -> object:
    """Complete ``{ min, max }`` with the unit implied by the quantity name."""
    _bounds_are_numbers(value)
    if isinstance(value, Mapping) and not isinstance(value, ValidityRange):
        given = value.get("unit", unit)
        if given != unit:
            raise ValueError(f"{name} is in {unit!r}, not {given!r}")
        return {**value, "unit": unit}
    return value


# ---------------------------------------------------------------------------
# applies_to and queries
# ---------------------------------------------------------------------------


class MassRange(_Model):
    """A mass range in kg: ``min`` included, ``max`` excluded, so ranges can tile without overlap.

    ``max`` may be ``inf``. Adjacent ranges ``[0, 100)`` and ``[100, inf)`` do not overlap.
    """

    min: NonNegativeNumber
    max: Annotated[float, BeforeValidator(_strict_number)]

    @model_validator(mode="after")
    def _ordered(self) -> Self:
        if math.isnan(self.max) or not self.max > self.min:
            raise ValueError(f"max {self.max} kg must be above min {self.min} kg")
        return self

    def contains(self, mass_kg: float) -> bool:
        """Whether ``mass_kg`` lies in ``[min, max)``."""
        return self.min <= mass_kg < self.max

    def overlaps(self, other: "MassRange") -> bool:
        """Whether some mass lies in both ranges."""
        return self.min < other.max and other.min < self.max


class AppliesTo(_Model):
    """Where an entry applies: every key given must match the query (ADR 0017 section 4).

    A key that is left out matches any query. ``alloy_id`` implies the alloy's ``alloy_family``
    (from the materials) and ``mold_type`` implies the ``mold`` class of that mold type record.
    ``thickness_range_m`` is reserved and rejected until a thickness measure is decided.
    """

    alloy_id: EntryId | None = None
    alloy_family: AlloyFamily | None = None
    mold_type: EntryId | None = None
    mold: MoldClass | None = None
    system: SystemType | None = None
    filter: FilterUse | None = None
    mass_range_kg: MassRange | None = None

    @model_validator(mode="before")
    @classmethod
    def _reserved_and_any(cls, data: object) -> object:
        if not isinstance(data, Mapping):
            return data
        for key in RESERVED_APPLIES_TO_KEYS:
            if key in data:
                raise ValueError(
                    f"applies_to key {key!r} is reserved until a local thickness measure is "
                    "decided (ADR 0017 open question 7)"
                )
        unknown = sorted(set(data) - set(APPLIES_TO_KEYS))
        if unknown:
            raise ValueError(
                f"unknown applies_to key(s) {', '.join(unknown)}; "
                f"known: {', '.join(APPLIES_TO_KEYS)}"
            )
        if data.get("filter") == "any":
            return {key: value for key, value in data.items() if key != "filter"}
        return data

    @property
    def keys(self) -> frozenset[str]:
        """The keys that are given."""
        return frozenset(key for key in APPLIES_TO_KEYS if getattr(self, key) is not None)

    def describe(self) -> str:
        """The given keys as ``key=value`` pairs, for messages and reports."""
        parts = []
        for key in APPLIES_TO_KEYS:
            value = getattr(self, key)
            if isinstance(value, MassRange):
                parts.append(f"{key}=[{value.min}, {value.max})")
            elif value is not None:
                parts.append(f"{key}={getattr(value, 'value', value)}")
        return ", ".join(parts) or "any"


class ProfileQuery(_Model):
    """What a value is needed for. Keys left out are unknown and match no entry that sets them.

    ``inputs`` holds the values the result depends on (see :data:`INPUT_QUANTITIES`), e.g.
    ``{"mass_kg": 62.5, "h_eff_m": 0.2}``; they are checked against an entry's ``input_domain``,
    select a ``mass_range_kg`` and are the abscissa of a table. Every input is above 0.

    ``mass_basis`` says which mass ``mass_kg`` is (casting or gross poured) and
    ``pour_time_definition`` names the pour time method record the calculation uses. An entry
    or override that states either (s, mu, a calibrated value, an entry with ``mass_range_kg``
    or a mass ``input_domain``) and a mass-time chart are checked against them: a mismatch is
    an error, a missing one an ``out_of_range`` warning.

    ``effective_head_method`` says how the effective head the calculation uses with the loss
    coefficient mu was obtained. A mu that states another method, or none, gives an
    ``out_of_range`` warning, never an error.
    """

    alloy_id: EntryId | None = None
    alloy_family: AlloyFamily | None = None
    mold_type: EntryId | None = None
    mold: MoldClass | None = None
    system: SystemType | None = None
    filter: FilterUse | None = None
    inputs: dict[str, PositiveNumber] = Field(default_factory=dict)
    mass_basis: MassBasis | None = None
    pour_time_definition: EntryId | None = None
    effective_head_method: EffectiveHeadMethod | None = None

    @field_validator("inputs")
    @classmethod
    def _known_inputs(cls, inputs: dict[str, float]) -> dict[str, float]:
        unknown = sorted(set(inputs) - set(INPUT_QUANTITIES))
        if unknown:
            raise ValueError(
                f"unknown input(s) {', '.join(unknown)}; known: {', '.join(INPUT_QUANTITIES)}"
            )
        return inputs


# ---------------------------------------------------------------------------
# Provenance shared by every entry
# ---------------------------------------------------------------------------


class DatasetRef(_Model):
    """A measurement file of the profile and its canonical hash (:func:`canonical_file_hash`)."""

    file: Text
    hash: Annotated[str, Field(pattern=_SHA256_PATTERN)]


class Spread(_Model):
    """Spread of the per-pour values behind a calibrated value: sample standard deviation,
    minimum and maximum, in the unit of the value."""

    std: NonNegativeNumber
    min: Number
    max: Number

    @model_validator(mode="after")
    def _ordered(self) -> Self:
        if self.min > self.max:
            raise ValueError(f"spread min {self.min} is above max {self.max}")
        return self


class _Entry(_Model):
    """Description, confidence, origin, source and the metadata the origin requires."""

    _allows_calibration: ClassVar[bool] = False

    description: Text
    confidence: Confidence
    origin: Origin
    source: SourceRef | Literal["TODO(source)"] | None = None

    method: Text | None = None
    instrument: Text | None = None
    date: IsoDate | None = None
    sample_reference: Text | None = None
    reason: Text | None = None
    author: Text | None = None
    manufacturer: Text | None = None
    document_title: Text | None = None
    document_version: Text | None = None
    notes: Text | None = None

    @model_validator(mode="after")
    def _check_provenance(self) -> Self:
        if self.origin not in PROFILE_ORIGINS:
            raise ValueError(
                f"origin {self.origin.value!r} describes material properties; put the value in "
                "materials/ (ADR 0010)"
            )
        if self.origin is Origin.FOUNDRY_CALIBRATION and not self._allows_calibration:
            raise ValueError("origin 'foundry_calibration' is accepted on parameters only")
        for name in missing_metadata(
            self.origin, lambda name: getattr(self, name, None) is not None
        ):
            raise ValueError(f"origin {self.origin.value!r} needs {name!r}")
        ceiling = CONFIDENCE_CEILINGS[self.origin]
        if confidence_exceeds(self.confidence, ceiling):
            raise ValueError(
                f"confidence {self.confidence.value!r} is above the ceiling {ceiling.value!r} "
                f"for origin {self.origin.value!r}"
            )
        return self

    @property
    def needs_source(self) -> bool:
        """Whether the source is still ``TODO(source)``."""
        return self.source == TODO_SOURCE

    @property
    def source_keys(self) -> tuple[str, ...]:
        """BibTeX keys this entry cites."""
        return (self.source.bibtex_key,) if isinstance(self.source, SourceRef) else ()

    @property
    def entry_key(self) -> str:
        """The id that names this entry in a source key; unique within a profile."""
        raise NotImplementedError

    def provenance_warnings(self, quantity: str) -> tuple[RuleWarning, ...]:
        """Warnings any result using this entry must carry (rule 11, as for materials)."""
        found: list[RuleWarning] = []
        if self.needs_source:
            found.append(
                RuleWarning(
                    code=WarningCode.MISSING_SOURCE,
                    quantity=quantity,
                    message=f"{quantity} has no source yet ({TODO_SOURCE})",
                )
            )
        if self.confidence is Confidence.LOW or self.origin is Origin.DEFAULT:
            found.append(
                RuleWarning(
                    code=WarningCode.LOW_CONFIDENCE,
                    quantity=quantity,
                    message=(
                        f"{quantity} has {self.confidence.value} confidence "
                        f"(origin: {self.origin.value})"
                    ),
                )
            )
        return tuple(found)


# ---------------------------------------------------------------------------
# Parameters
# ---------------------------------------------------------------------------


_LOSS_COEFFICIENT_ID: Final = "loss_coefficient"
"""The parameter id of the loss coefficient mu of the choke formula (``process/loss_coefficient``,
ADR 0017 section 1). Its mass is the gross poured mass (ADR 0017 section 6)."""

_MU_BASIS: Final[MassBasis] = "gross_poured"
"""The mass basis of the loss coefficient mu (ADR 0017 section 6)."""

_MU_MASS_BASIS: Final = (
    f"the mass of the loss coefficient mu ({_LOSS_COEFFICIENT_ID}) is the gross poured mass, so "
    "its mass_basis is 'gross_poured' (ADR 0017 section 6)"
)


_HEAD_METHOD_OF_MU_ONLY: Final = (
    "effective_head_method is accepted only for the loss coefficient mu "
    f"({_LOSS_COEFFICIENT_ID}), which is calibrated with an effective head"
)


def _input_domain(value: object) -> object:
    if not isinstance(value, Mapping):
        return value
    unknown = sorted(set(value) - set(INPUT_QUANTITIES))
    if unknown:
        raise ValueError(
            f"unknown input_domain quantity(ies) {', '.join(unknown)}; "
            f"known: {', '.join(INPUT_QUANTITIES)}"
        )
    return {
        name: _with_unit(bounds, INPUT_QUANTITIES[name], f"input_domain {name}")
        for name, bounds in value.items()
    }


class Parameter(_Entry):
    """A scalar process value (``[[parameters]]``), e.g. the loss coefficient of the choke formula.

    ``id`` is the parameter id the resolver looks up; several entries may share it with
    different ``applies_to``. Each then needs an ``entry_id`` (the entry's own id in source keys)
    unless its ``id`` is still unique in the profile. ``valid_range`` bounds the value itself;
    ``input_domain`` bounds the query inputs the value may be used for (rule 11).

    ``foundry_calibration`` needs ``dataset``, ``sample_count`` (at least two), ``spread``,
    ``input_domain`` and ``pour_time_definition`` (the id of the pour time method record whose
    definition the pours used). ``dataset``, ``sample_count`` and ``spread`` are accepted only for
    that origin. A parameter in ``s/kg^0.5`` (the pour time coefficient s) needs ``mass_basis``;
    another spelling of that unit (``s*kg^-0.5``) is refused.

    A parameter with ``mass_range_kg`` in ``applies_to`` or ``mass_kg`` in ``input_domain``
    states in ``mass_basis`` which mass that is (casting or gross poured). One without it,
    written before this was required (the fixture profiles at revision 2), still loads, and
    every value resolved from it carries an ``out_of_range`` warning that names it. The mass of
    the loss coefficient mu (id ``loss_coefficient``) is the gross poured mass: a mu with a mass
    key and no ``mass_basis`` is checked as one that states ``gross_poured``
    (:attr:`checked_mass_basis`).

    ``effective_head_method`` (accepted only for mu) states how the effective heads mu was
    calibrated with were obtained: mu = m/(rho*A*t*sqrt(2*g*H_eff)) holds for that method only.
    It is optional, and a mu without it gives an ``out_of_range`` warning when it is resolved.
    """

    _allows_calibration: ClassVar[bool] = True

    id: EntryId
    entry_id: EntryId | None = None
    value: Number
    unit: ValueUnit
    valid_range: Annotated[ValidityRange, BeforeValidator(_bounds_are_numbers)]
    applies_to: AppliesTo = AppliesTo()
    input_domain: Annotated[dict[str, ValidityRange] | None, BeforeValidator(_input_domain)] = None
    dataset: DatasetRef | None = None
    sample_count: Annotated[Count, Field(ge=2)] | None = None
    spread: Spread | None = None
    pour_time_definition: EntryId | None = None
    mass_basis: MassBasis | None = None
    effective_head_method: EffectiveHeadMethod | None = None

    @model_validator(mode="after")
    def _check_parameter(self) -> Self:
        if self.valid_range.unit != self.unit:
            raise ValueError(
                f"valid_range unit {self.valid_range.unit!r} differs from unit {self.unit!r}"
            )
        if not self.valid_range.contains(self.value):
            raise ValueError(
                f"value {self.value} is outside its own valid_range "
                f"{self.valid_range.format_bounds()}"
            )
        if self.input_domain is not None and not self.input_domain:
            raise ValueError("input_domain must name at least one input; leave it out instead")
        if self.origin is not Origin.FOUNDRY_CALIBRATION:
            for name in ("dataset", "sample_count", "spread"):
                if getattr(self, name) is not None:
                    raise ValueError(f"{name} is accepted only with origin 'foundry_calibration'")
        is_s = self.unit == SQRT_MASS_COEFFICIENT_UNIT
        if is_s and self.mass_basis is None:
            raise ValueError(f"a parameter in {SQRT_MASS_COEFFICIENT_UNIT!r} needs mass_basis")
        _check_mass_basis(self, accepted=is_s)
        if self.id == _LOSS_COEFFICIENT_ID and self.mass_basis not in (None, _MU_BASIS):
            raise ValueError(_MU_MASS_BASIS)
        if self.id != _LOSS_COEFFICIENT_ID and self.effective_head_method is not None:
            raise ValueError(_HEAD_METHOD_OF_MU_ONLY)
        return self

    @property
    def checked_mass_basis(self) -> MassBasis | None:
        """The mass basis a query is checked against: ``mass_basis``, or for a loss coefficient
        mu with a mass key that states none, the gross poured mass."""
        if self.mass_basis is None and self.id == _LOSS_COEFFICIENT_ID and _mass_keys(self):
            return _MU_BASIS
        return self.mass_basis

    @property
    def entry_key(self) -> str:
        """``entry_id`` if given, else ``id``."""
        return self.entry_id or self.id


# ---------------------------------------------------------------------------
# Presets (ADR 0016 section 4)
# ---------------------------------------------------------------------------


def choke_element(ratio: Sequence[float]) -> ChokeElement:
    """Return the choke of a ratio ``[sprue_bottom, runner, ingate]``: the smallest element.

    On a tie the sprue bottom wins (ADR 0016 section 3). A tie between runner and ingate below
    the sprue bottom is read as the ingate, the choke of a pressurized system.
    """
    smallest = min(ratio)
    if ratio[0] == smallest:
        return "sprue_bottom"
    if ratio[2] == smallest:
        return "ingate"
    return "runner"


_SYSTEM_CHOKE: Final[Mapping[str, ChokeElement]] = {
    "unpressurized": "sprue_bottom",
    "naturally_pressurized": "sprue_bottom",
    "pressurized": "ingate",
}


class Preset(_Entry):
    """A gating ratio preset in the schema of ADR 0016: ``ratio = [sprue_bottom, runner, ingate]``.

    An unpressurized preset also needs runner and ingate numbers both strictly larger than
    the sprue bottom, so ``[1, 1, 1]`` can only be naturally pressurized.

    The choke of the ratio must agree with ``system_type``: the sprue bottom for unpressurized
    and naturally pressurized systems, the ingates for pressurized ones; otherwise the preset
    fails validation. ``applies_to`` takes no ``system`` key: a query's ``system`` is matched
    against ``system_type``. With ``mass_range_kg`` it states ``mass_basis``, as a parameter does.
    """

    id: EntryId
    ratio: tuple[PositiveNumber, PositiveNumber, PositiveNumber]
    system_type: SystemType
    applies_to: AppliesTo = AppliesTo()
    mass_basis: MassBasis | None = None

    @model_validator(mode="after")
    def _check_preset(self) -> Self:
        if self.applies_to.system is not None:
            raise ValueError("a preset states its system in system_type, not in applies_to")
        _check_mass_basis(self)
        choke = choke_element(self.ratio)
        expected = _SYSTEM_CHOKE[self.system_type]
        if choke != expected:
            raise ValueError(
                f"the choke of ratio {list(self.ratio)} is the {choke.replace('_', ' ')}, but a "
                f"{self.system_type.replace('_', ' ')} system needs it at the "
                f"{expected.replace('_', ' ')} (ADR 0016)"
            )
        sprue_bottom, runner, ingate = self.ratio
        if self.system_type == "unpressurized" and not (
            runner > sprue_bottom and ingate > sprue_bottom
        ):
            raise ValueError(
                f"ratio {list(self.ratio)} does not grow downstream of the sprue bottom, but an "
                "unpressurized system needs a runner and an ingate both larger than the sprue "
                "bottom"
            )
        return self

    @property
    def entry_key(self) -> str:
        """The preset id."""
        return self.id


# ---------------------------------------------------------------------------
# Records
# ---------------------------------------------------------------------------


class _Record(_Entry):
    id: EntryId

    @property
    def entry_key(self) -> str:
        """The record id."""
        return self.id


class LadleRecord(_Record):
    """A ladle (``process/``): capacity and, for a bottom-pour ladle, its nozzle diameter."""

    kind: Literal["ladle"]
    capacity_kg: PositiveNumber
    nozzle_diameter_m: PositiveNumber | None = None


class BasinRecord(_Record):
    """A pouring basin (``process/``): its height."""

    kind: Literal["basin"]
    height_m: PositiveNumber


class MoldRecord(_Record):
    """A mold type (``process/``), e.g. green sand or no-bake. Its id is the ``mold_type`` key.

    ``mold_class`` is the ADR 0016 class it implies in ``applies_to``; ``material_id`` names an
    ADR 0010 material of kind ``mold``; ``flask_heights_m`` lists the flask heights in use.
    """

    kind: Literal["mold"]
    mold_class: MoldClass
    material_id: EntryId
    flask_heights_m: tuple[PositiveNumber, ...] = ()


class PourTimeMethodRecord(_Record):
    """A pour time method (``process/``) and the definition of the measured time.

    ``method`` is an ADR 0016 method id (``sqrt_mass``, ``chart``, ``manual``,
    ``handbook_<id>``). ``start_event`` and ``stop_event`` say when the time starts and stops.
    ``sqrt_mass`` and ``chart`` need ``mass_basis``; ``chart`` names its ``table`` (a table id in
    this profile, over ``mass_kg``).
    """

    kind: Literal["pour_time_method"]
    method: Annotated[str, Field(pattern=_POUR_TIME_METHOD_PATTERN)]
    start_event: Text
    stop_event: Text
    mass_basis: MassBasis | None = None
    table: EntryId | None = None

    @model_validator(mode="after")
    def _check_method(self) -> Self:
        if self.method in ("sqrt_mass", "chart") and self.mass_basis is None:
            raise ValueError(f"method {self.method!r} needs mass_basis")
        if (self.method == "chart") != (self.table is not None):
            raise ValueError("table is required for, and only for, method 'chart'")
        return self


def pour_time_method_mismatches(
    unit: str, mass_basis: MassBasis | None, record: PourTimeMethodRecord
) -> tuple[str, ...]:
    """How a value contradicts the pour time method record its ``pour_time_definition`` names.

    A value in ``s/kg^0.5`` (the coefficient s of tau = s * sqrt(m)) needs a ``sqrt_mass``
    method with its ``mass_basis``. Any other value (mu, or one with ``mass_basis`` for a mass
    range) keeps its own basis. The profile checker applies this to a parameter and
    :class:`ProfileResolver` to a project override.

    Args:
        unit: the unit of the value.
        mass_basis: the ``mass_basis`` the value states.
        record: the record its ``pour_time_definition`` names.

    Returns:
        One message per mismatch, empty if the value agrees with the record.
    """
    if unit != SQRT_MASS_COEFFICIENT_UNIT:
        return ()
    mismatches: list[str] = []
    if record.method != "sqrt_mass":
        mismatches.append(
            f"pour_time_definition {record.id!r} has method {record.method!r}; a parameter in "
            f"{SQRT_MASS_COEFFICIENT_UNIT!r} needs a 'sqrt_mass' method"
        )
    if mass_basis != record.mass_basis:
        stated = (
            "states no mass_basis"
            if record.mass_basis is None
            else f"has mass_basis {record.mass_basis!r}"
        )
        mismatches.append(
            f"mass_basis is {mass_basis!r}, but its pour_time_definition {record.id!r} {stated}"
        )
    return tuple(mismatches)


class PourRecord(_Record):
    """One measured pour (``measurements/``, ADR 0017 section 6). Always a foundry measurement.

    The head is given either as ``sprue_height_m`` (H), ``height_above_ingate_m`` (P) and
    ``casting_height_m`` (C), or as ``h_eff_m`` with ``h_eff_method`` (how it was obtained: free
    text, or a method of :data:`EffectiveHeadMethod`; see :attr:`effective_head_method`).
    The metal level must reach the top of the casting: H must not be below P.
    ``pour_time_definition`` names the pour time method record whose definition the time uses;
    ``ladle``, ``basin``, ``mold_type`` and ``filter`` name records of this profile (no
    ``filter`` means no filter was used). ``casting_reference`` is pseudonymous.
    """

    kind: Literal["pour"]
    casting_reference: Text
    alloy_id: EntryId
    casting_mass_kg: PositiveNumber
    gross_poured_mass_kg: PositiveNumber
    pour_time_s: PositiveNumber
    pour_time_definition: EntryId
    pouring_temperature_k: PositiveNumber
    sprue_height_m: PositiveNumber | None = None
    height_above_ingate_m: NonNegativeNumber | None = None
    casting_height_m: PositiveNumber | None = None
    h_eff_m: PositiveNumber | None = None
    h_eff_method: Text | None = None
    choke_area_m2: PositiveNumber
    system: SystemType
    mold_type: EntryId
    ladle: EntryId | None = None
    basin: EntryId | None = None
    filter: EntryId | None = None

    @model_validator(mode="after")
    def _check_pour(self) -> Self:
        if self.origin is not Origin.FOUNDRY_MEASUREMENT:
            raise ValueError("a pour is a measurement: origin must be 'foundry_measurement'")
        for name in ("date", "author"):
            if getattr(self, name) is None:
                raise ValueError(f"a pour needs {name!r}")
        if self.gross_poured_mass_kg < self.casting_mass_kg:
            raise ValueError("gross_poured_mass_kg must not be below casting_mass_kg")
        hpc = (self.sprue_height_m, self.height_above_ingate_m, self.casting_height_m)
        has_hpc = any(value is not None for value in hpc)
        has_h_eff = self.h_eff_m is not None or self.h_eff_method is not None
        if has_hpc == has_h_eff or (has_hpc and None in hpc):
            raise ValueError(
                "give either sprue_height_m, height_above_ingate_m and casting_height_m, or "
                "h_eff_m with h_eff_method"
            )
        if has_h_eff and (self.h_eff_m is None or self.h_eff_method is None):
            raise ValueError("h_eff_m and h_eff_method go together")
        if (
            self.height_above_ingate_m is not None
            and self.casting_height_m is not None
            and self.height_above_ingate_m > self.casting_height_m
        ):
            raise ValueError("height_above_ingate_m must not exceed casting_height_m")
        if (
            self.sprue_height_m is not None
            and self.height_above_ingate_m is not None
            and self.sprue_height_m < self.height_above_ingate_m
        ):
            raise ValueError(
                f"sprue_height_m (H = {self.sprue_height_m} m) is below height_above_ingate_m "
                f"(P = {self.height_above_ingate_m} m): the metal level is below the top of the "
                "casting, so it cannot fill"
            )
        # No separate check that H - P^2/(2*C) is above 0: with P <= C and P <= H it is at
        # least H / 2, and h_eff_m is a positive number.
        return self

    @property
    def effective_head_m(self) -> float | None:
        """H_eff of the pour: ``h_eff_m`` if given, else H - P^2/(2*C) (ADR 0016 section 3).

        ``None`` only while the head fields are incomplete (validation then fails).
        """
        if self.h_eff_m is not None:
            return self.h_eff_m
        sprue, above, casting = (
            self.sprue_height_m,
            self.height_above_ingate_m,
            self.casting_height_m,
        )
        if sprue is None or above is None or casting is None:
            return None
        return sprue - above**2 / (2.0 * casting)

    @property
    def effective_head_method(self) -> EffectiveHeadMethod:
        """The method of :attr:`effective_head_m`: ``two_heights`` for H, P and C; for
        ``h_eff_m`` the method that ``h_eff_method`` names, and ``other`` for any other text."""
        if self.h_eff_m is None:
            return "two_heights"
        for method in get_args(EffectiveHeadMethod):
            if self.h_eff_method == method:
                return cast(EffectiveHeadMethod, method)
        return "other"


class SleeveRecord(_Record):
    """A riser sleeve (``catalogs/sleeves/``), cylindrical: inner diameter, height and wall.

    ``material_id`` names an ADR 0010 material of kind ``mold`` (for Solid, ADR 0014).
    ``modulus_extension_factor`` is f in M_A = f * M_G, from the record's origin (usually the
    vendor document). For cast steel, f comes from the public layer (ADR 0017 section 1); a
    sleeve record's f serves other alloys, and steel only through a project override.
    """

    kind: Literal["sleeve"]
    manufacturer: Text
    product: Text
    sleeve_type: Literal["insulating", "exothermic", "insulating_exothermic"]
    inner_diameter_m: PositiveNumber
    height_m: PositiveNumber
    wall_thickness_m: PositiveNumber
    material_id: EntryId
    modulus_extension_factor: PositiveNumber | None = None


class FilterRecord(_Record):
    """A filter (``catalogs/filters/``, ADR 0016 section 6).

    ``grade`` is the manufacturer's pore grade designation (e.g. ``"10 ppi"``), a label that is
    never used in a calculation. A ``rectangular`` filter has ``length_m`` and ``width_m``, a
    ``round`` one ``diameter_m``. ``capacity_kg_per_m2`` is f_c, ``min_area_ratio_to_choke`` is k
    (filter face area at least k times the choke area), ``flow_rate_kg_per_s`` the flow capacity.
    """

    kind: Literal["filter"]
    manufacturer: Text
    product: Text
    grade: Text
    shape: Literal["rectangular", "round"]
    length_m: PositiveNumber | None = None
    width_m: PositiveNumber | None = None
    diameter_m: PositiveNumber | None = None
    thickness_m: PositiveNumber
    capacity_kg_per_m2: PositiveNumber | None = None
    min_area_ratio_to_choke: PositiveNumber | None = None
    flow_rate_kg_per_s: PositiveNumber | None = None

    @model_validator(mode="after")
    def _check_shape(self) -> Self:
        rectangular = (self.length_m, self.width_m)
        if self.shape == "rectangular" and (None in rectangular or self.diameter_m is not None):
            raise ValueError("a rectangular filter has length_m and width_m, not diameter_m")
        if self.shape == "round" and (self.diameter_m is None or rectangular != (None, None)):
            raise ValueError("a round filter has diameter_m, not length_m or width_m")
        return self


class ChillRecord(_Record):
    """A chill (``catalogs/chills/``): ADR 0010 material, shape and dimensions, and who makes it.

    A ``block`` has ``length_m``, ``width_m`` and ``thickness_m``; a ``cylinder`` has
    ``diameter_m`` and ``length_m``. Give ``manufacturer`` or ``made_in_house = true``.
    """

    kind: Literal["chill"]
    material_id: EntryId
    shape: Literal["block", "cylinder"]
    length_m: PositiveNumber
    width_m: PositiveNumber | None = None
    thickness_m: PositiveNumber | None = None
    diameter_m: PositiveNumber | None = None
    made_in_house: Annotated[bool, Strict()] = False

    @model_validator(mode="after")
    def _check_chill(self) -> Self:
        block = (self.width_m, self.thickness_m)
        if self.shape == "block" and (None in block or self.diameter_m is not None):
            raise ValueError("a block chill has length_m, width_m and thickness_m")
        if self.shape == "cylinder" and (self.diameter_m is None or block != (None, None)):
            raise ValueError("a cylinder chill has diameter_m and length_m")
        if (self.manufacturer is None) == (not self.made_in_house):
            raise ValueError("give either manufacturer or made_in_house = true")
        return self


Record = Annotated[
    LadleRecord
    | BasinRecord
    | MoldRecord
    | PourTimeMethodRecord
    | PourRecord
    | SleeveRecord
    | FilterRecord
    | ChillRecord,
    Field(discriminator="kind"),
]
"""A typed record, selected by its ``kind``."""


# ---------------------------------------------------------------------------
# Tables
# ---------------------------------------------------------------------------


class ProfileTable(_Entry):
    """A piecewise-linear table y(x) (``[[tables]]``), e.g. a foundry's mass-time chart.

    ``x_quantity`` names the query input it is evaluated at (one of :data:`INPUT_QUANTITIES`),
    which also fixes the unit of ``x``. Between points the value is interpolated linearly;
    outside the span nothing is extrapolated and the result has an ``out_of_range`` warning.
    Like parameters, several tables may share an ``id`` with different ``applies_to``; with
    ``mass_range_kg`` a table states ``mass_basis``, as a parameter does.
    """

    id: EntryId
    entry_id: EntryId | None = None
    x_quantity: str
    x: tuple[Number, ...] = Field(min_length=2)
    y: tuple[Number, ...] = Field(min_length=2)
    y_unit: SiUnit
    applies_to: AppliesTo = AppliesTo()
    mass_basis: MassBasis | None = None

    @field_validator("x_quantity")
    @classmethod
    def _known_quantity(cls, name: str) -> str:
        if name not in INPUT_QUANTITIES:
            raise ValueError(f"unknown x_quantity {name!r}; known: {', '.join(INPUT_QUANTITIES)}")
        return name

    @model_validator(mode="after")
    def _check_table(self) -> Self:
        self.table()
        _check_mass_basis(self)
        return self

    @property
    def entry_key(self) -> str:
        """``entry_id`` if given, else ``id``."""
        return self.entry_id or self.id

    def table(self) -> PiecewiseLinearTable:
        """The points as a :class:`PiecewiseLinearTable`."""
        try:
            return PiecewiseLinearTable.from_points(
                self.x, self.y, x_unit=INPUT_QUANTITIES[self.x_quantity], y_unit=self.y_unit
            )
        except ValidationError as error:
            raise ValueError(_format_validation_error(error)) from None


class GradedRow(_Model):
    """One row of a graded table: the value of one grade for dimensions in
    ``[dimension_min_m, dimension_max_m)`` (``dimension_max_m`` may be ``inf``)."""

    grade: Text
    dimension_min_m: NonNegativeNumber
    dimension_max_m: Annotated[float, BeforeValidator(_strict_number)]
    value: Number

    @model_validator(mode="after")
    def _ordered(self) -> Self:
        if math.isnan(self.dimension_max_m) or not self.dimension_max_m > self.dimension_min_m:
            raise ValueError(
                f"dimension_max_m {self.dimension_max_m} m must be above dimension_min_m "
                f"{self.dimension_min_m} m"
            )
        return self

    def contains(self, dimension_m: float) -> bool:
        """Whether ``dimension_m`` lies in ``[dimension_min_m, dimension_max_m)``."""
        return self.dimension_min_m <= dimension_m < self.dimension_max_m

    def describe(self) -> str:
        """The dimension range as ``[min, max) m``, for messages."""
        return f"[{self.dimension_min_m}, {self.dimension_max_m}) m"


class GradedTable(_Entry):
    """A graded lookup table (``[[graded_tables]]``, only in ``protected/``), e.g. a tolerance
    table of a purchased standard (ADR 0017 section 2).

    A value is looked up by grade and dimension (in m): the row of that grade whose half-open
    range ``[dimension_min_m, dimension_max_m)`` holds the dimension. It is never interpolated
    or extrapolated: an unknown grade or a dimension outside every row of its grade is an
    error (:meth:`ProfileResolver.graded_value`). Rows of one grade must not overlap; a gap
    between them is allowed and is outside every row. The id is unique in the profile.
    """

    id: EntryId
    unit: SiUnit
    rows: tuple[GradedRow, ...] = Field(min_length=1)

    @model_validator(mode="after")
    def _rows_do_not_overlap(self) -> Self:
        for grade in self.grades:
            rows = sorted(self.rows_of(grade), key=lambda row: row.dimension_min_m)
            for index in range(1, len(rows)):
                first, second = rows[index - 1], rows[index]
                if second.dimension_min_m < first.dimension_max_m:
                    raise ValueError(
                        f"rows of grade {grade!r} overlap: {first.describe()} and "
                        f"{second.describe()}"
                    )
        return self

    @property
    def entry_key(self) -> str:
        """The ``id``."""
        return self.id

    @property
    def grades(self) -> tuple[str, ...]:
        """The grades of the table, in the order of their first row."""
        return tuple(dict.fromkeys(row.grade for row in self.rows))

    def rows_of(self, grade: str) -> tuple[GradedRow, ...]:
        """The rows of one grade, in file order."""
        return tuple(row for row in self.rows if row.grade == grade)

    def row(self, grade: str, dimension_m: float) -> GradedRow | None:
        """The row of ``grade`` whose range holds ``dimension_m``, or ``None``."""
        return next((row for row in self.rows_of(grade) if row.contains(dimension_m)), None)


# ---------------------------------------------------------------------------
# Files and the manifest
# ---------------------------------------------------------------------------


class ProfileFile(_Model):
    """The top level of one profile data file."""

    parameters: tuple[Parameter, ...] = ()
    presets: tuple[Preset, ...] = ()
    records: tuple[Record, ...] = ()
    tables: tuple[ProfileTable, ...] = ()
    graded_tables: tuple[GradedTable, ...] = ()

    @model_validator(mode="after")
    def _not_empty(self) -> Self:
        if not self.entries:
            raise ValueError("a profile data file needs at least one entry")
        return self

    @property
    def entries(self) -> tuple[Parameter | Preset | Record | ProfileTable | GradedTable, ...]:
        """Every entry of the file."""
        return (*self.parameters, *self.presets, *self.records, *self.tables, *self.graded_tables)


class ChangelogEntry(_Model):
    """One line of the manifest's changelog.

    ``content_hash`` is written by ``check_profile --release``: the hash the revision was
    released with, so changed content cannot be released again under the same revision.
    """

    revision: Annotated[Count, Field(ge=1)]
    date: IsoDate
    author: Text
    summary: Text
    content_hash: Annotated[str, Field(pattern=_SHA256_PATTERN)] | None = None


class Manifest(_Model):
    """``profile.toml``: identity, revision, status and content hash of a profile."""

    id: EntryId
    name: Text
    schema_version: Count
    revision: Annotated[Count, Field(ge=1)]
    status: ProfileStatus
    date: IsoDate
    authors: tuple[Text, ...] = Field(min_length=1)
    content_hash: Annotated[str, Field(pattern=_SHA256_PATTERN)] | None = None
    changelog: tuple[ChangelogEntry, ...] = ()

    @field_validator("schema_version")
    @classmethod
    def _known_schema(cls, version: int) -> int:
        if version not in PROFILE_SCHEMA_VERSIONS:
            known = ", ".join(str(item) for item in sorted(PROFILE_SCHEMA_VERSIONS))
            raise ValueError(f"unknown schema_version {version}; this program reads {known}")
        return version

    @model_validator(mode="after")
    def _check_manifest(self) -> Self:
        if self.status == "released":
            if self.content_hash is None:
                raise ValueError(
                    "a released profile needs content_hash (run check_profile --release)"
                )
            entry = self.changelog_entry(self.revision)
            if entry is None or entry.content_hash != self.content_hash:
                raise ValueError(
                    f"a released profile records its content_hash in the changelog entry of "
                    f"revision {self.revision} (run check_profile --release)"
                )
        seen: set[int] = set()
        for entry in self.changelog:
            if entry.revision > self.revision:
                raise ValueError(
                    f"changelog revision {entry.revision} is above the profile revision "
                    f"{self.revision}"
                )
            if entry.revision in seen:
                raise ValueError(f"changelog revision {entry.revision} is given more than once")
            seen.add(entry.revision)
        return self

    def changelog_entry(self, revision: int) -> ChangelogEntry | None:
        """The changelog entry of a revision, or ``None``."""
        return next((entry for entry in self.changelog if entry.revision == revision), None)


@dataclass(frozen=True)
class Section:
    """A profile subdirectory: which arrays and record kinds its files may hold."""

    arrays: frozenset[str]
    record_kinds: frozenset[str] = frozenset()


SECTIONS: Final[Mapping[str, Section]] = {
    "process": Section(
        frozenset({"parameters", "presets", "records", "tables"}),
        frozenset({"ladle", "basin", "mold", "pour_time_method"}),
    ),
    "measurements": Section(frozenset({"records"}), frozenset({"pour"})),
    "catalogs/sleeves": Section(frozenset({"records"}), frozenset({"sleeve"})),
    "catalogs/filters": Section(frozenset({"records"}), frozenset({"filter"})),
    "catalogs/chills": Section(frozenset({"records"}), frozenset({"chill"})),
    "protected": Section(frozenset({"tables", "graded_tables"})),
}
"""Profile subdirectories with data files (``*.toml`` directly in them), by relative path."""

_HASH_EXCLUDED_MANIFEST_FIELDS: Final = ("content_hash", "status", "changelog")
_ARRAYS: Final = ("parameters", "presets", "records", "tables", "graded_tables")


class ProfileLoadError(Exception):
    """A profile cannot be read, parsed or validated, or its content hash does not match."""

    def __init__(self, path: Path, message: str) -> None:
        super().__init__(f"{path}: {message}")
        self.path = path
        self.message = message


def _format_validation_error(error: ValidationError) -> str:
    parts = []
    for item in error.errors():
        location = ".".join(str(part) for part in item["loc"])
        message = item["msg"].removeprefix("Value error, ")
        parts.append(f"{location}: {message}" if location else message)
    return "; ".join(parts)


def load_manifest(directory: Path) -> Manifest:
    """Load and validate ``profile.toml`` of a profile directory.

    Every TOML file of a profile must be UTF-8 without a byte order mark, as TOML requires
    (:mod:`mrfoundry.core.tomlfile`).

    Raises:
        ProfileLoadError: if the directory or manifest is missing, ``directory`` is not a
            directory or cannot be checked, or the manifest is not valid UTF-8, starts with a
            UTF-8 byte order mark, is not valid TOML or fails the schema.
    """
    problem = path_checks.directory_problem(directory, "profile")
    if problem is not None:
        raise ProfileLoadError(directory, problem)
    path = directory / MANIFEST_FILE
    raw = load_toml_file(path, ProfileLoadError)
    try:
        return Manifest.model_validate(raw)
    except ValidationError as error:
        raise ProfileLoadError(path, _format_validation_error(error)) from error


def read_profile_file(path: Path, section: str) -> ProfileFile:
    """Load one data file of ``section`` (a key of :data:`SECTIONS`) and validate it.

    Raises:
        ProfileLoadError: if the file cannot be read, is not valid UTF-8, starts with a UTF-8
            byte order mark, is not valid TOML, fails the schema, or holds an array or record
            kind that does not belong in its section.
    """
    raw = load_toml_file(path, ProfileLoadError)
    rules = SECTIONS[section]
    for name in raw:
        if name in _ARRAYS and name not in rules.arrays:
            raise ProfileLoadError(path, f"[[{name}]] does not belong in {section}/")
    try:
        parsed = ProfileFile.model_validate(raw)
    except ValidationError as error:
        raise ProfileLoadError(path, _format_validation_error(error)) from error
    for record in parsed.records:
        if record.kind not in rules.record_kinds:
            raise ProfileLoadError(
                path, f"record {record.id!r} of kind {record.kind!r} does not belong in {section}/"
            )
    return parsed


def profile_data_files(
    directory: Path, *, on_error: path_checks.PathReadErrorHandler | None = None
) -> tuple[tuple[str, Path], ...]:
    """The data files of a profile as ``(section, path)``, sorted by path.

    These are the entries of a section directory whose name ends in ``.toml`` (lowercase)
    after a non-empty stem. An entry that is not a regular file (a named pipe, ...) is listed
    too, so that loading it reports it (``not a regular file``) without opening it
    (:func:`mrfoundry.core.tomlfile.read_toml_text`).

    Raises:
        ProfileLoadError: if a section directory cannot be checked or listed. With ``on_error``
            the error goes there instead, and the other sections are still listed.
    """
    report = _raise_load_error if on_error is None else on_error
    found: list[tuple[str, Path]] = []
    for section in SECTIONS:
        folder = directory / section
        if path_checks.is_directory(folder, on_error=report):
            found.extend(
                (section, path)
                for path in path_checks.list_directory(folder, on_error=report)
                if path.suffix == ".toml"
            )
    return tuple(sorted(found, key=lambda item: item[1].relative_to(directory).as_posix()))


def unexpected_profile_paths(
    directory: Path, *, on_error: path_checks.PathReadErrorHandler | None = None
) -> tuple[Path, ...]:
    """Paths that look like profile data but would not be loaded (rule 11: never skipped).

    These are entries other than directories whose name ends in ``.toml`` in any letter case
    (also a file named just ``.toml``): outside ``profile.toml``, the section directories and
    ``materials/``, and in a section directory when :func:`profile_data_files` does not list
    them (a suffix that is not lowercase, or the name ``.toml``). A named pipe or another
    entry that is not a regular file is listed too; it is never opened here. A section
    directory or ``catalogs/`` that is a symbolic link is searched as well, any other linked
    directory is not. The ``materials/`` directory is checked by the materials loader.

    Raises:
        ProfileLoadError: if the directory or one below it (other than ``materials/``) cannot be
            listed, or an entry cannot be checked, so that such a path could be missed. With
            ``on_error`` the error goes there instead, and the rest is still searched.
    """
    report = _raise_load_error if on_error is None else on_error
    unexpected: list[Path] = []
    for path in _searched_paths(directory, report):
        if not path.name.lower().endswith(".toml"):
            continue
        relative = path.relative_to(directory)
        if relative.as_posix() == MANIFEST_FILE:
            continue
        if relative.parent.as_posix() in SECTIONS and path.suffix == ".toml":
            continue
        if not path_checks.is_directory(path, on_error=report):
            unexpected.append(path)
    return tuple(unexpected)


# ---------------------------------------------------------------------------
# Canonical hash
# ---------------------------------------------------------------------------


def _canonical(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {str(key): _canonical(item) for key, item in value.items()}
    if isinstance(value, list | tuple):
        return [_canonical(item) for item in value]
    if isinstance(value, datetime.date | datetime.time):
        return value.isoformat()
    if isinstance(value, float) and value.is_integer():
        return int(value)  # 100.0, 1e2 and 100 are one number
    return value


def canonical_json(value: Any) -> str:
    """Serialize parsed TOML data to canonical JSON: sorted keys, no blanks, dates as ISO text.

    Formatting of the TOML source (whitespace, comments, key order, quoting, number notation)
    does not change the result: a float with an integral value is written as that integer, so
    ``100``, ``100.0`` and ``1e2`` are one number; other floats are written in Python's shortest
    round-trip form. Whether a field must be an integer or a number is checked by the schema,
    not by the hash.
    """
    return json.dumps(_canonical(value), sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def canonical_bibtex(text: str) -> str:
    """The canonical form of a ``refs.bib`` for the content hash.

    The ``%`` comments outside entries are left out
    (:func:`mrfoundry.core.bibtex.bibtex_without_comments`) and every run of whitespace becomes
    one blank, as BibTeX itself reads it, so re-indenting, re-wrapping or editing such a comment
    does not change the hash. The order and text of the entries do, including a line inside an
    entry that starts with ``%``: there it is plain text that the parser reads.
    """
    return " ".join(bibtex_without_comments(text).split())


def canonical_file_hash(path: Path) -> str:
    """SHA-256 of one TOML file in canonical JSON form (the ``hash`` of a ``dataset``).

    Raises:
        ProfileLoadError: if the file cannot be read or is not a regular file (never opened),
            is not valid UTF-8, starts with a UTF-8 byte order mark, is not valid TOML, or holds
            an integer with more digits than Python converts.
    """
    return _sha256(_canonical_content(path, load_toml_file(path, ProfileLoadError)))


def read_profile_refs(directory: Path) -> str | None:
    """The text of the profile's optional ``refs.bib``, or ``None`` when there is none.

    A ``refs.bib`` that is there but cannot be read (a directory, a dangling symbolic link, not
    valid UTF-8, ...) raises with the line the checkers report for it
    (:func:`mrfoundry.core.bibtex.bibtex_read_error`). Anything else that is not a regular file
    (a named pipe, a device, ...) is not opened, since reading it could wait forever. A
    ``refs.bib`` with an entry that is never closed, which would hide every entry after it,
    raises the same way (:func:`mrfoundry.core.bibtex.bibtex_problem_error`).

    Raises:
        ProfileLoadError: if ``refs.bib`` is there but cannot be read, or an entry in it is
            never closed.
    """
    refs = directory / REFS_FILE
    try:
        if not path_checks.path_exists(refs, follow_symlinks=False):
            return None
        if path_checks.path_exists(refs) and not (
            path_checks.path_is_file(refs) or path_checks.path_is_dir(refs)
        ):
            raise OSError("not a regular file")
        text = refs.read_text(encoding="utf-8")
    except BIBTEX_READ_ERRORS as error:
        raise ProfileLoadError(refs, bibtex_read_message(error)) from error
    problems = parse_bibtex(text).problems
    if problems:
        raise ProfileLoadError(refs, bibtex_problem_message(problems[0]))
    return text


def profile_content_hash(directory: Path, *, omit_refs_not_a_regular_file: bool = False) -> str:
    """The content hash of a profile (ADR 0017 section 2).

    SHA-256 over the canonical JSON of ``[[relative path, content], ...]`` sorted by path, for
    ``profile.toml`` (without ``content_hash``, ``status`` and ``changelog``, so releasing does
    not change the hash), ``refs.bib`` (in :func:`canonical_bibtex` form), every section data
    file and every ``materials/*.toml``. Each TOML file is parsed and written as
    :func:`canonical_json`, so formatting does not change the hash.

    ``omit_refs_not_a_regular_file`` leaves out a ``refs.bib`` that is not a regular file (a
    directory, a dangling symbolic link, ...) as if there were none, instead of raising. The
    checker uses it to still compare a released hash after it has reported that ``refs.bib``
    once.

    Raises:
        ProfileLoadError: if a directory of the profile, at any depth, cannot be listed, a TOML
            file cannot be read, is not valid UTF-8, starts with a UTF-8 byte order mark or is
            not valid TOML, the name of a file is not valid UTF-8, or ``refs.bib`` cannot be
            read or holds an entry that is never closed (:func:`read_profile_refs`).
    """
    path_checks.walk_directory(directory, on_error=_raise_load_error)
    refs = directory / REFS_FILE
    try:
        omit_refs = omit_refs_not_a_regular_file and not path_checks.path_is_file(refs)
    except OSError as error:
        raise ProfileLoadError(refs, bibtex_read_message(error)) from error
    if omit_refs:
        return _content_hash(directory, None)
    return _content_hash(directory, read_profile_refs(directory))


def _content_hash(directory: Path, refs_text: str | None) -> str:
    """:func:`profile_content_hash` with the text of ``refs.bib`` already read (``None``: none)."""
    items: list[tuple[str, str]] = []
    manifest = load_toml_file(directory / MANIFEST_FILE, ProfileLoadError)
    for name in _HASH_EXCLUDED_MANIFEST_FIELDS:
        manifest.pop(name, None)
    items.append((MANIFEST_FILE, _canonical_content(directory / MANIFEST_FILE, manifest)))
    if refs_text is not None:
        items.append((REFS_FILE, canonical_json(canonical_bibtex(refs_text))))
    paths = [path for _, path in profile_data_files(directory)]
    materials = directory / MATERIALS_DIR
    if has_materials(directory):
        paths.extend(material_files(materials, on_error=_raise_load_error))
    for path in paths:
        name = path.relative_to(directory).as_posix()
        try:
            name.encode("utf-8")
        except UnicodeEncodeError as error:
            message = "the file name is not valid UTF-8, so it has no content hash; rename it"
            raise ProfileLoadError(path, message) from error
        items.append((name, _canonical_content(path, load_toml_file(path, ProfileLoadError))))
    items.sort(key=lambda item: item[0])
    # The canonical JSON of [[name, content], ...], put together from that of each content.
    return _sha256(f"[{','.join(f'[{canonical_json(name)},{text}]' for name, text in items)}]")


# ---------------------------------------------------------------------------
# The loaded profile
# ---------------------------------------------------------------------------

Entry = Parameter | Preset | Record | ProfileTable | GradedTable


def profile_source_key(profile_id: str, revision: int, entry_key: str) -> str:
    """The source key of a profile entry: ``profile:<id>@r<revision>#<entry id>``.

    It matches ``BIBTEX_KEY_PATTERN`` (no blanks, commas, braces or parentheses), so a rule
    accepts it like a BibTeX key (ADR 0017 section 4).
    """
    return f"profile:{profile_id}@r{revision}#{entry_key}"


@dataclass(frozen=True)
class Profile:
    """A loaded foundry profile. Build it with :func:`load_profile`.

    ``materials`` is the ADR 0010 registry: the public layer with the profile's ``materials/``
    on top (or the public layer alone when the profile has none).
    """

    directory: Path
    manifest: Manifest
    parameters: tuple[Parameter, ...]
    presets: tuple[Preset, ...]
    records: tuple[Record, ...]
    tables: tuple[ProfileTable, ...]
    materials: MaterialRegistry
    bibtex_keys: frozenset[str]
    content_hash: str
    paths: Mapping[str, Path] = field(default_factory=dict)
    """The file each entry was loaded from, by entry key."""
    graded_tables: tuple[GradedTable, ...] = ()
    """The graded tables of ``protected/``."""

    @property
    def id(self) -> str:
        """The profile id."""
        return self.manifest.id

    @property
    def revision(self) -> int:
        """The profile revision."""
        return self.manifest.revision

    @property
    def is_draft(self) -> bool:
        """Whether it is a draft: each parameter, preset and table value resolved with it warns."""
        return self.manifest.status == "draft"

    @property
    def entries(self) -> tuple[Entry, ...]:
        """Every entry of the profile."""
        return (*self.parameters, *self.presets, *self.records, *self.tables, *self.graded_tables)

    def source_key(self, entry_key: str) -> str:
        """The source key of an entry of this profile."""
        return profile_source_key(self.id, self.revision, entry_key)

    def record(self, record_id: str) -> Record | None:
        """The record with this id, or ``None``."""
        return next((record for record in self.records if record.id == record_id), None)

    def records_of(self, kind: str) -> tuple[Record, ...]:
        """Every record of a kind, e.g. ``"sleeve"``."""
        return tuple(record for record in self.records if record.kind == kind)

    def preset(self, preset_id: str) -> Preset | None:
        """The preset with this id, or ``None``."""
        return next((preset for preset in self.presets if preset.id == preset_id), None)

    def alloy_family(self, alloy_id: str) -> AlloyFamily | None:
        """The family of an alloy in the materials, or ``None`` if it is not an alloy there."""
        material = self.materials.get(alloy_id)
        if material is None or material.material.kind is not MaterialKind.ALLOY:
            return None
        return material.material.family

    def mold_class(self, mold_type: str) -> MoldClass | None:
        """The mold class of a mold type record, or ``None`` if there is no such record."""
        record = self.record(mold_type)
        return record.mold_class if isinstance(record, MoldRecord) else None


def _entries_with_paths(
    files: Iterable[tuple[Path, ProfileFile]],
) -> Iterator[tuple[Path, Entry]]:
    for path, parsed in files:
        for entry in parsed.entries:
            yield path, entry


def load_profile(directory: Path, *, public_materials_dir: Path) -> Profile:
    """Load a foundry profile directory.

    Raises:
        ProfileLoadError: if the manifest or a data file is invalid, a file looks like profile
            data but would not load, a directory of the profile cannot be listed, the name of a
            file is not valid UTF-8, an entry key repeats, ``refs.bib`` is there but cannot be
            read or holds an entry that is never closed (:func:`read_profile_refs`), the
            materials do not load on top of ``public_materials_dir``, or a released profile's
            content does not match its ``content_hash``.
    """
    manifest = load_manifest(directory)
    for path in unexpected_profile_paths(directory):
        raise ProfileLoadError(path, unexpected_profile_path_message(directory, path))
    files = [
        (path, read_profile_file(path, section)) for section, path in profile_data_files(directory)
    ]
    paths: dict[str, Path] = {}
    for path, entry in _entries_with_paths(files):
        if entry.entry_key in paths:
            raise ProfileLoadError(
                path,
                f"entry id {entry.entry_key!r} is already used in {paths[entry.entry_key]}; "
                "give each entry a unique id (entry_id for parameters and tables)",
            )
        paths[entry.entry_key] = path
    refs_text = read_profile_refs(directory)
    content_hash = _content_hash(directory, refs_text)
    if manifest.status == "released" and manifest.content_hash != content_hash:
        raise ProfileLoadError(
            directory / MANIFEST_FILE,
            f"released profile {manifest.id!r} r{manifest.revision} does not match its "
            f"content_hash (content changed after release: increase the revision, set status "
            f'= "draft", then release again)',
        )
    bibtex_keys = frozenset() if refs_text is None else parse_bibtex(refs_text).keys
    materials_dir = directory / MATERIALS_DIR
    try:
        materials = (
            load_materials(public_materials_dir, materials_dir)
            if has_materials(directory)
            else load_materials(public_materials_dir)
        )
    except MaterialLoadError as error:
        raise ProfileLoadError(error.path, error.message) from error
    return Profile(
        directory=directory,
        manifest=manifest,
        parameters=tuple(e for _, p in files for e in p.parameters),
        presets=tuple(e for _, p in files for e in p.presets),
        records=tuple(e for _, p in files for e in p.records),
        tables=tuple(e for _, p in files for e in p.tables),
        materials=materials,
        bibtex_keys=bibtex_keys,
        content_hash=content_hash,
        paths=paths,
        graded_tables=tuple(e for _, p in files for e in p.graded_tables),
    )


# ---------------------------------------------------------------------------
# Matching and specificity
# ---------------------------------------------------------------------------

Implications = tuple[Callable[[str], AlloyFamily | None], Callable[[str], MoldClass | None]]
"""How to find the family of an alloy id and the class of a mold type."""


def _closure(applies_to: AppliesTo) -> frozenset[str]:
    """The keys of an entry with the keys its keys imply."""
    keys = set(applies_to.keys)
    if "alloy_id" in keys:
        keys.add("alloy_family")
    if "mold_type" in keys:
        keys.add("mold")
    return frozenset(keys)


def _implied_values(applies_to: AppliesTo, implications: Implications) -> dict[str, object]:
    family_of, class_of = implications
    values: dict[str, object] = {
        key: getattr(applies_to, key) for key in applies_to.keys if key != "mass_range_kg"
    }
    if applies_to.alloy_id is not None and applies_to.alloy_family is None:
        values["alloy_family"] = family_of(applies_to.alloy_id)
    if applies_to.mold_type is not None and applies_to.mold is None:
        values["mold"] = class_of(applies_to.mold_type)
    return values


def _more_specific(first: AppliesTo, second: AppliesTo) -> bool:
    """Whether ``first`` is more specific than ``second`` (ADR 0017 section 4).

    Every key of ``second`` is a key of ``first`` or implied by one of them, and ``first`` has
    more keys counting the implied ones (so ``alloy_id`` is more specific than
    ``alloy_family``).
    """
    return _closure(second) < _closure(first)


@dataclass(frozen=True)
class Conflict:
    """Two entries with one id that a single query could both match, neither more specific."""

    entry_id: str
    first: str
    second: str
    message: str


def applies_to_conflicts(
    entries: Sequence[Parameter | ProfileTable], implications: Implications
) -> tuple[Conflict, ...]:
    """Find entries of one id that make a resolution depend on file order (checker errors).

    Two entries conflict when some query can match both (equal values on their common keys,
    after implications, and overlapping ``mass_range_kg``) and neither is more specific, unless
    a third entry of that id is more specific than both and matches every query that matches
    both: the resolver then picks the third entry, so the pair is not ambiguous.
    """
    conflicts: list[Conflict] = []
    for index, first in enumerate(entries):
        for second in entries[index + 1 :]:
            if first.id != second.id or type(first) is not type(second):
                continue
            if _more_specific(first.applies_to, second.applies_to) or _more_specific(
                second.applies_to, first.applies_to
            ):
                continue
            if not _compatible(first.applies_to, second.applies_to, implications):
                continue
            if any(
                third.id == first.id
                and type(third) is type(first)
                and third is not first
                and third is not second
                and _resolves_pair(
                    third.applies_to, first.applies_to, second.applies_to, implications
                )
                for third in entries
            ):
                continue
            both_mass = (
                first.applies_to.mass_range_kg is not None
                and second.applies_to.mass_range_kg is not None
            )
            same_keys = first.applies_to.keys == second.applies_to.keys
            if both_mass and same_keys:
                message = "overlapping mass_range_kg within one key set"
            else:
                message = (
                    "a query can match both and neither is more specific "
                    f"({first.applies_to.describe()} / {second.applies_to.describe()})"
                )
            conflicts.append(Conflict(first.id, first.entry_key, second.entry_key, message))
    return tuple(conflicts)


def _resolves_pair(
    third: AppliesTo, first: AppliesTo, second: AppliesTo, implications: Implications
) -> bool:
    """Whether ``third`` is more specific than both and matches every query matching both.

    A query that matches ``first`` and ``second`` satisfies the keys of both (with their
    implied family and mold class) and lies in both mass ranges. ``third`` matches it when each
    of its keys is among those with the same value and its mass range holds their intersection.
    """
    if not (_more_specific(third, first) and _more_specific(third, second)):
        return False
    known = {**_implied_values(first, implications), **_implied_values(second, implications)}
    for key in third.keys - {"mass_range_kg"}:
        if key not in known or known[key] is None or known[key] != getattr(third, key):
            return False
    if third.mass_range_kg is None:
        return True
    ranges = [item for item in (first.mass_range_kg, second.mass_range_kg) if item is not None]
    if not ranges:
        return False
    low = max(item.min for item in ranges)
    high = min(item.max for item in ranges)
    return third.mass_range_kg.min <= low and high <= third.mass_range_kg.max


def _compatible(first: AppliesTo, second: AppliesTo, implications: Implications) -> bool:
    first_values = _implied_values(first, implications)
    second_values = _implied_values(second, implications)
    for key in first_values.keys() & second_values.keys():
        one, other = first_values[key], second_values[key]
        if one is not None and other is not None and one != other:
            return False
    first_mass, second_mass = first.mass_range_kg, second.mass_range_kg
    return first_mass is None or second_mass is None or first_mass.overlaps(second_mass)


# ---------------------------------------------------------------------------
# Resolution
# ---------------------------------------------------------------------------


class ResolutionLayer(StrEnum):
    """Where a resolved value comes from, first match wins (ADR 0017 section 4)."""

    PROJECT_OVERRIDE = "project_override"
    PROFILE = "profile"
    PUBLIC = "public"


class ProjectOverride(_Model):
    """A value the engineer sets for one project (stored by the project, never in the profile).

    Without ``source`` the result carries ``missing_source`` (ADR 0012). A value outside the
    ``valid_range`` of the profile entry or public constant it overrides carries
    ``out_of_range`` (rule 11). ``confidence`` is the engineer's own statement: ADR 0017 sets no
    origin and so no confidence ceiling for overrides (an open question for a human).

    ``mass_basis`` and ``pour_time_definition`` are checked against the query like those of a
    profile entry. An override of the pour time coefficient s (a value in ``s/kg^0.5``) or of
    the loss coefficient mu (id ``loss_coefficient``) must state both, or it fails validation.
    Another spelling of ``s/kg^0.5`` (``s*kg^-0.5``) is refused, as in a profile entry.
    The mass of mu is the gross poured mass. With a profile, ``pour_time_definition`` must be a
    pour time method record of it, and an override of s must name a ``sqrt_mass`` method with
    its ``mass_basis``, as the profile checker requires of a profile entry (both checked by
    :class:`ProfileResolver`; see :func:`pour_time_method_mismatches`).

    An override of mu may state ``effective_head_method``, checked against the query like that
    of a profile entry: a mismatch, or an override without it, is an ``out_of_range`` warning.
    """

    parameter_id: EntryId
    value: Number
    unit: ValueUnit
    reason: Text
    author: Text
    date: IsoDate
    confidence: Confidence
    source: SourceRef | None = None
    mass_basis: MassBasis | None = None
    pour_time_definition: EntryId | None = None
    effective_head_method: EffectiveHeadMethod | None = None

    @model_validator(mode="after")
    def _check_override(self) -> Self:
        is_mu = self.parameter_id == _LOSS_COEFFICIENT_ID
        if is_mu and self.mass_basis not in (None, _MU_BASIS):
            raise ValueError(_MU_MASS_BASIS)
        if not is_mu and self.effective_head_method is not None:
            raise ValueError(_HEAD_METHOD_OF_MU_ONLY)
        if not self.needs_pour_time_basis:
            return self
        missing = [
            name
            for name, stated in (
                ("mass_basis", self.mass_basis),
                ("pour_time_definition", self.pour_time_definition),
            )
            if stated is None
        ]
        if missing:
            what = (
                f"the loss coefficient mu ({_LOSS_COEFFICIENT_ID})"
                if is_mu
                else f"the pour time coefficient s (a value in {SQRT_MASS_COEFFICIENT_UNIT!r})"
            )
            verb = "is" if len(missing) == 1 else "are"
            raise ValueError(
                f"a project override of {what} states mass_basis and pour_time_definition; "
                f"{' and '.join(missing)} {verb} missing"
            )
        return self

    @property
    def needs_pour_time_basis(self) -> bool:
        """Whether it overrides s or mu, so needs ``mass_basis`` and ``pour_time_definition``."""
        return self.unit == SQRT_MASS_COEFFICIENT_UNIT or self.parameter_id == _LOSS_COEFFICIENT_ID


Candidate = Parameter | Constant | ProjectOverride | Preset | ProfileTable | GradedTable
"""Anything the resolver can return or report as overridden."""


@dataclass(frozen=True)
class Resolved[T]:
    """A resolved value with its provenance (ADR 0017 section 4).

    Attributes:
        id: the parameter, preset or table id that was asked for.
        result: the value with unit, warnings and source keys for the rule.
        layer: where the value comes from.
        confidence: the confidence of the values used (the lowest of them).
        entry: the entry the value comes from.
        overridden: every other matching candidate, in resolution order, as ``(layer, entry)``.
    """

    id: str
    result: Result[T]
    layer: ResolutionLayer
    confidence: Confidence
    entry: Candidate
    overridden: tuple[tuple[ResolutionLayer, Candidate], ...] = ()


class ProfileResolutionError(Exception):
    """A query is contradictory, ambiguous in the profile, or asks for the wrong unit."""


class ProfileResolver:
    """Resolve values for a project: override, then profile, then public layer, then nothing.

    Args:
        profile: the project's foundry profile, or ``None`` for the public layer only.
        constants: the public ``data/constants`` registry (entries match every query).
        public_presets: the public gating ratio presets (ADR 0016 ``data/rulesets``).
        public_materials: the public material registry, used when ``profile`` is ``None``.
        overrides: the project's overrides.

    Raises:
        ProfileResolutionError: if a parameter is overridden more than once, or, with a
            profile, an override names a ``pour_time_definition`` that is not a pour time
            method record of it (as :meth:`expand` refuses for a query), or an override of s
            (a value in ``s/kg^0.5``) names one that is not a ``sqrt_mass`` method with its
            ``mass_basis`` (as the profile checker reports for a profile entry).
    """

    def __init__(
        self,
        profile: Profile | None,
        *,
        constants: Mapping[str, Constant] | None = None,
        public_presets: Sequence[Preset] = (),
        public_materials: MaterialRegistry | None = None,
        overrides: Sequence[ProjectOverride] = (),
    ) -> None:
        self._profile = profile
        self._constants = dict(constants or {})
        self._public_presets = tuple(public_presets)
        self._public_materials = public_materials
        by_id: dict[str, ProjectOverride] = {}
        for override in overrides:
            if override.parameter_id in by_id:
                raise ProfileResolutionError(
                    f"parameter {override.parameter_id!r} is overridden more than once"
                )
            by_id[override.parameter_id] = override
            definition = override.pour_time_definition
            if profile is None or definition is None:
                continue
            record = profile.record(definition)
            if not isinstance(record, PourTimeMethodRecord):
                raise ProfileResolutionError(
                    f"the project override of {override.parameter_id} has pour_time_definition "
                    f"{definition!r}, which is not a pour time method record of {self._where()}"
                )
            mismatches = pour_time_method_mismatches(override.unit, override.mass_basis, record)
            if mismatches:
                raise ProfileResolutionError(
                    f"the project override of {override.parameter_id}: {'; '.join(mismatches)}"
                )
        self._overrides = by_id

    @property
    def profile(self) -> Profile | None:
        """The profile in use."""
        return self._profile

    # -- implications ---------------------------------------------------------------------

    def _family_of(self, alloy_id: str) -> AlloyFamily | None:
        if self._profile is not None:
            return self._profile.alloy_family(alloy_id)
        registry = self._public_materials
        material = registry.get(alloy_id) if registry is not None else None
        if material is None or material.material.kind is not MaterialKind.ALLOY:
            return None
        return material.material.family

    def _class_of(self, mold_type: str) -> MoldClass | None:
        return self._profile.mold_class(mold_type) if self._profile is not None else None

    @property
    def implications(self) -> Implications:
        """How alloy ids imply families and mold types imply mold classes here."""
        return (self._family_of, self._class_of)

    def _where(self) -> str:
        profile = self._profile
        if profile is None:
            return "the public layer (no foundry profile)"
        return f"foundry profile {profile.id!r} r{profile.revision}"

    def expand(self, query: ProfileQuery) -> ProfileQuery:
        """Fill in the family implied by ``alloy_id`` and the class implied by ``mold_type``.

        Raises:
            ProfileResolutionError: if ``alloy_id`` is not an alloy in the materials, or
                ``mold_type`` is not a mold record of the profile (a typo or another
                foundry's id must not fall back to a less specific value, rule 11), or the
                query states a family or class that contradicts its alloy or mold type.
        """
        update: dict[str, object] = {}
        if query.alloy_id is not None:
            family = self._family_of(query.alloy_id)
            if family is None:
                raise ProfileResolutionError(
                    f"alloy {query.alloy_id!r} is not an alloy in the materials of {self._where()}"
                )
            if query.alloy_family not in (None, family):
                raise ProfileResolutionError(
                    f"alloy {query.alloy_id!r} is {family.value}, not "
                    f"{query.alloy_family.value if query.alloy_family else None}"
                )
            update["alloy_family"] = family
        if query.mold_type is not None:
            mold_class = self._class_of(query.mold_type)
            if mold_class is None:
                raise ProfileResolutionError(
                    f"mold type {query.mold_type!r} is not a mold record of {self._where()}"
                )
            if query.mold not in (None, mold_class):
                raise ProfileResolutionError(
                    f"mold type {query.mold_type!r} is a {mold_class} mold, not {query.mold}"
                )
            update["mold"] = mold_class
        if query.pour_time_definition is not None:
            method = self.record(query.pour_time_definition)
            if not isinstance(method, PourTimeMethodRecord):
                raise ProfileResolutionError(
                    f"pour time definition {query.pour_time_definition!r} is not a pour time "
                    f"method record of {self._where()}"
                )
        return query.model_copy(update=update) if update else query

    @staticmethod
    def _matches(applies_to: AppliesTo, query: ProfileQuery) -> bool:
        for key in applies_to.keys:
            if key == "mass_range_kg":
                mass = query.inputs.get("mass_kg")
                assert applies_to.mass_range_kg is not None
                if mass is None or not applies_to.mass_range_kg.contains(mass):
                    return False
            elif getattr(query, key) != getattr(applies_to, key):
                return False
        return True

    def matches(self, applies_to: AppliesTo, query: ProfileQuery) -> bool:
        """Whether an ``applies_to`` matches a query (after implications)."""
        return self._matches(applies_to, self.expand(query))

    @staticmethod
    def _most_specific[E: (Parameter, ProfileTable)](
        matched: Sequence[E],
    ) -> tuple[E, tuple[E, ...]]:
        best = [
            entry
            for entry in matched
            if not any(_more_specific(other.applies_to, entry.applies_to) for other in matched)
        ]
        if len(best) != 1:
            names = ", ".join(entry.entry_key for entry in best)
            raise ProfileResolutionError(
                f"entries {names} of {matched[0].id!r} match the query and none is more "
                "specific; run the profile checker"
            )
        chosen = best[0]
        rest = sorted(
            (entry for entry in matched if entry is not chosen),
            key=lambda entry: -len(_closure(entry.applies_to)),
        )
        return chosen, tuple(rest)

    # -- warnings ---------------------------------------------------------------------------

    def _draft_warnings(self, quantity: str) -> tuple[RuleWarning, ...]:
        profile = self._profile
        if profile is None or not profile.is_draft:
            return ()
        return (
            RuleWarning(
                code=WarningCode.LOW_CONFIDENCE,
                quantity=quantity,
                message=(
                    f"foundry profile {profile.id!r} r{profile.revision} is a draft: its values "
                    "are not reviewed and released"
                ),
            ),
        )

    @staticmethod
    def _domain_warnings(
        domain: Mapping[str, ValidityRange] | None, query: ProfileQuery, quantity: str
    ) -> tuple[RuleWarning, ...]:
        found: list[RuleWarning] = []
        for name, valid in (domain or {}).items():
            given = query.inputs.get(name)
            if given is None:
                found.append(
                    RuleWarning(
                        code=WarningCode.OUT_OF_RANGE,
                        quantity=quantity,
                        valid_range=valid,
                        message=(
                            f"{quantity} is valid for {name} in {valid.format_bounds()}; "
                            f"{name} was not given, so this was not checked"
                        ),
                    )
                )
                continue
            warning = valid.check(given, quantity=name)
            if warning is not None:
                found.append(
                    warning.model_copy(
                        update={
                            "message": f"{quantity}: {warning.message} (input_domain)",
                        }
                    )
                )
        return tuple(found)

    # -- parameters -------------------------------------------------------------------------

    def parameter(
        self, parameter_id: str, query: ProfileQuery, *, unit: str
    ) -> Resolved[float] | None:
        """Resolve a scalar parameter, or return ``None`` when no layer has it (ADR 0012: the
        explicit parameter then stays required; there is no hidden default).

        Raises:
            ProfileResolutionError: if a candidate is not in ``unit``, the query contradicts
                itself or names an unknown alloy, mold type or pour time definition, the
                profile is ambiguous for it, or the chosen entry states another
                ``mass_basis`` or ``pour_time_definition`` than the query.

        A public value used although profile entries need a ``mass_kg`` the query lacks, and a
        profile entry used although more specific ones need it, carry an ``out_of_range``
        warning that names those entries (rule 11).
        """
        expanded = self.expand(query)
        candidates: list[tuple[ResolutionLayer, Parameter | Constant | ProjectOverride]] = []
        override = self._overrides.get(parameter_id)
        if override is not None:
            candidates.append((ResolutionLayer.PROJECT_OVERRIDE, override))
        of_id: list[Parameter] = []
        if self._profile is not None:
            of_id = [entry for entry in self._profile.parameters if entry.id == parameter_id]
            matched = [entry for entry in of_id if self._matches(entry.applies_to, expanded)]
            if matched:
                chosen, rest = self._most_specific(matched)
                candidates.extend((ResolutionLayer.PROFILE, entry) for entry in (chosen, *rest))
        constant = self._constants.get(parameter_id)
        if constant is not None:
            candidates.append((ResolutionLayer.PUBLIC, constant))
        if not candidates:
            return None
        for _, candidate in candidates:
            if candidate.unit != unit:
                raise ProfileResolutionError(
                    f"{parameter_id} is given in {candidate.unit!r}, but {unit!r} was asked for"
                )
        layer, entry = candidates[0]
        result, confidence = self._parameter_result(parameter_id, entry, expanded)
        result = result.with_warnings(*self._head_method_warnings(parameter_id, entry, expanded))
        if isinstance(entry, ProjectOverride) and len(candidates) > 1:
            result = result.with_warnings(
                *self._override_range_warnings(parameter_id, entry, candidates[1])
            )
        if layer is ResolutionLayer.PUBLIC:
            result = result.with_warnings(
                *self._missing_input_warnings(parameter_id, of_id, expanded)
            )
        elif isinstance(entry, Parameter):
            result = result.with_warnings(
                *self._less_specific_warnings(parameter_id, entry, of_id, expanded)
            )
        result = result.with_warnings(*self._draft_warnings(parameter_id))
        return Resolved(
            id=parameter_id,
            result=result,
            layer=layer,
            confidence=confidence,
            entry=entry,
            overridden=tuple(candidates[1:]),
        )

    @staticmethod
    def _override_range_warnings(
        parameter_id: str,
        override: ProjectOverride,
        overridden: tuple[ResolutionLayer, Parameter | Constant | ProjectOverride],
    ) -> tuple[RuleWarning, ...]:
        """``out_of_range`` when an override leaves the ``valid_range`` of the value it
        replaces (the profile entry or public constant that would apply without it, rule 11)."""
        layer, entry = overridden
        if isinstance(entry, ProjectOverride):  # pragma: no cover - one override per id
            return ()
        warning = entry.valid_range.check(override.value, quantity=parameter_id)
        if warning is None:
            return ()
        return (
            warning.model_copy(
                update={
                    "message": (
                        f"{warning.message} (project override; the range is that of the "
                        f"{layer.value} value it overrides)"
                    )
                }
            ),
        )

    @staticmethod
    def _basis_warnings(
        quantity: str,
        entry_key: str,
        checks: Iterable[tuple[str, Sequence[str], str | None]],
    ) -> tuple[RuleWarning, ...]:
        """Check what an entry states against the query, as ``(name, stated, given)``.

        ``stated`` holds the values the entry is valid with (empty: it states none, so nothing
        is checked); ``given`` is the query's value. One not given is an ``out_of_range``
        warning.

        Raises:
            ProfileResolutionError: if the query gives a value the entry does not state (ADR
                0016 and ADR 0017 section 6: a value is valid only with the mass basis and
                pour time definition it was made for).
        """
        found: list[RuleWarning] = []
        for name, stated, given in checks:
            if not stated:
                continue
            allowed = ", ".join(repr(value) for value in stated)
            if len(stated) > 1:
                allowed = f"one of {allowed}"
            if given is None:
                found.append(
                    RuleWarning(
                        code=WarningCode.OUT_OF_RANGE,
                        quantity=quantity,
                        message=(
                            f"{quantity} is valid only with {name} {allowed}; {name} was "
                            "not given, so this was not checked"
                        ),
                    )
                )
            elif given not in stated:
                raise ProfileResolutionError(
                    f"{quantity} ({entry_key}) is valid only with {name} {allowed}, but the "
                    f"query has {given!r}"
                )
        return tuple(found)

    @classmethod
    def _parameter_basis_warnings(
        cls, parameter_id: str, entry: Parameter, query: ProfileQuery
    ) -> tuple[RuleWarning, ...]:
        """Check the parameter's ``mass_basis`` (:attr:`Parameter.checked_mass_basis`) and
        ``pour_time_definition`` against the query.

        Raises:
            ProfileResolutionError: if the query states another basis or definition.
        """
        basis, definition = entry.checked_mass_basis, entry.pour_time_definition
        return cls._basis_warnings(
            parameter_id,
            entry.entry_key,
            (
                ("mass_basis", () if basis is None else (basis,), query.mass_basis),
                (
                    "pour_time_definition",
                    () if definition is None else (definition,),
                    query.pour_time_definition,
                ),
            ),
        )

    @staticmethod
    def _missing_basis_warnings(
        quantity: str, entry: Parameter | Preset | ProfileTable
    ) -> tuple[RuleWarning, ...]:
        """``out_of_range`` for an entry with a mass key but no ``mass_basis`` (written before
        it was required, e.g. the fixture profiles at revision 2): the basis is not checked."""
        keys = _mass_keys(entry)
        basis = entry.checked_mass_basis if isinstance(entry, Parameter) else entry.mass_basis
        if not keys or basis is not None:
            return ()
        return (
            RuleWarning(
                code=WarningCode.OUT_OF_RANGE,
                quantity=quantity,
                message=(
                    f"{quantity} ({entry.entry_key}) has {' and '.join(keys)} but states no "
                    "mass_basis (casting or gross_poured), so the query's mass basis was not "
                    "checked against it"
                ),
            ),
        )

    @classmethod
    def _entry_basis_warnings(
        cls, quantity: str, entry: Preset | ProfileTable, query: ProfileQuery
    ) -> tuple[RuleWarning, ...]:
        """Check the ``mass_basis`` of a preset or table with ``mass_range_kg`` against the query.

        Raises:
            ProfileResolutionError: if the query states another basis.
        """
        basis = entry.mass_basis
        stated = () if basis is None else (basis,)
        return (
            *cls._missing_basis_warnings(quantity, entry),
            *cls._basis_warnings(
                quantity, entry.entry_key, (("mass_basis", stated, query.mass_basis),)
            ),
        )

    @classmethod
    def _override_basis_warnings(
        cls, parameter_id: str, override: ProjectOverride, query: ProfileQuery
    ) -> tuple[RuleWarning, ...]:
        """Check an override's ``mass_basis`` and ``pour_time_definition`` against the query
        (an override of s or mu states both, :class:`ProjectOverride`).

        Raises:
            ProfileResolutionError: if the query states another basis or definition.
        """
        return cls._basis_warnings(
            parameter_id,
            "project override",
            (
                (name, () if stated is None else (stated,), given)
                for name, stated, given in (
                    ("mass_basis", override.mass_basis, query.mass_basis),
                    (
                        "pour_time_definition",
                        override.pour_time_definition,
                        query.pour_time_definition,
                    ),
                )
            ),
        )

    @classmethod
    def _head_method_warnings(
        cls, parameter_id: str, entry: Parameter | Constant | ProjectOverride, query: ProfileQuery
    ) -> tuple[RuleWarning, ...]:
        """``out_of_range`` unless the loss coefficient mu states the effective-head method of
        the query: mu = m/(rho*A*t*sqrt(2*g*H_eff)) belongs to the method of its H_eff.

        Another method, no method (always so for a public constant) and ``other``, which does
        not say which method it is, are warnings, never errors.
        """
        if parameter_id != _LOSS_COEFFICIENT_ID:
            return ()
        if isinstance(entry, Constant):
            stated, key = None, "public constant"
        elif isinstance(entry, ProjectOverride):
            stated, key = entry.effective_head_method, "project override"
        else:
            stated, key = entry.effective_head_method, entry.entry_key
        given = query.effective_head_method
        what = f"{parameter_id} ({key})"
        if stated is None:
            message = (
                f"{what} states no effective_head_method, so it was not checked that the "
                "effective head of the query comes from the method mu was calibrated with"
            )
        elif stated == "other":
            message = (
                f"{what} is valid only with effective_head_method 'other', which does not say "
                "which method it is, so it was not checked against the effective head of the query"
            )
        elif given is None:
            return cls._basis_warnings(
                parameter_id, key, (("effective_head_method", (stated,), None),)
            )
        elif given != stated:
            message = (
                f"{what} is valid only with effective_head_method {stated!r}, but the query has "
                f"{given!r}: the difference between the two methods goes into the choke area"
            )
        else:
            return ()
        return (RuleWarning(code=WarningCode.OUT_OF_RANGE, quantity=parameter_id, message=message),)

    def _missing_input_warnings(
        self, parameter_id: str, entries: Sequence[Parameter], query: ProfileQuery
    ) -> tuple[RuleWarning, ...]:
        """``out_of_range`` for a public value used because profile entries of the id need an
        input the query does not give (e.g. ``mass_kg`` for ``mass_range_kg``).

        An entry counts when every key the query gives agrees with it (after implications):
        it could then apply with the missing input given.
        """
        needing: list[str] = []
        inputs: list[str] = []
        for entry in entries:
            missing = self._missing_inputs(entry.applies_to, query)
            if missing:
                needing.append(entry.entry_key)
                inputs.extend(name for name in missing if name not in inputs)
        if not needing:
            return ()
        verb = "was" if len(inputs) == 1 else "were"
        return (
            RuleWarning(
                code=WarningCode.OUT_OF_RANGE,
                quantity=parameter_id,
                message=(
                    f"{parameter_id}: {self._where()} has values for it ({', '.join(needing)}) "
                    f"that need {', '.join(inputs)}, which {verb} not given; the public value "
                    "is used"
                ),
            ),
        )

    def _missing_inputs(self, applies_to: AppliesTo, query: ProfileQuery) -> tuple[str, ...]:
        """The query inputs ``applies_to`` needs and the query lacks, or ``()`` when the query
        contradicts a key of it (it then does not apply whatever the inputs)."""
        if applies_to.mass_range_kg is None or "mass_kg" in query.inputs:
            return ()
        for key, value in _implied_values(applies_to, self.implications).items():
            given = getattr(query, key)
            if value is not None and given is not None and given != value:
                return ()
        return ("mass_kg",)

    def _less_specific_warnings[E: (Parameter, ProfileTable)](
        self, quantity: str, chosen: E, entries: Sequence[E], query: ProfileQuery
    ) -> tuple[RuleWarning, ...]:
        """``out_of_range`` for a profile entry used because more specific ``entries`` of its id
        need the ``mass_kg`` the query does not give (for ``mass_range_kg``).

        An entry counts when only the mass keeps it from matching: every other key of it must
        match the query, so one that needs a second key the query lacks does not count.
        """
        if "mass_kg" in query.inputs:
            return ()
        left_out = [
            entry.entry_key
            for entry in entries
            if entry.applies_to.mass_range_kg is not None
            and _more_specific(entry.applies_to, chosen.applies_to)
            and self._matches(entry.applies_to.model_copy(update={"mass_range_kg": None}), query)
        ]
        if not left_out:
            return ()
        return (
            RuleWarning(
                code=WarningCode.OUT_OF_RANGE,
                quantity=quantity,
                message=(
                    f"{quantity}: {self._where()} has more specific entries for it "
                    f"({', '.join(left_out)}) that need mass_kg, which was not given; the less "
                    f"specific entry {chosen.entry_key} is used"
                ),
            ),
        )

    def _chart_basis_warnings(
        self, table_id: str, chosen: ProfileTable, query: ProfileQuery
    ) -> tuple[RuleWarning, ...]:
        """Check a chart table against the pour time method records that name it.

        A table named by the ``table`` of pour time method records is a mass-time chart: it is
        valid only with one of those records as ``pour_time_definition`` and with the
        ``mass_basis`` of that record (of all of them when the query names none). When the
        query names none and the records state different ``mass_basis`` (a checker error a
        draft can still load with), the basis is not checked and an ``out_of_range`` warning
        says so. A table no method names is not checked.

        Raises:
            ProfileResolutionError: if the query states another definition or basis.
        """
        methods = [
            record
            for record in self.records("pour_time_method")
            if isinstance(record, PourTimeMethodRecord) and record.table == table_id
        ]
        if not methods:
            return ()
        named = next((m for m in methods if m.id == query.pour_time_definition), None)
        bases = (named,) if named is not None else methods
        stated_bases = tuple(dict.fromkeys(m.mass_basis for m in bases if m.mass_basis is not None))
        ambiguous: tuple[RuleWarning, ...] = ()
        if len(stated_bases) > 1:
            listed = ", ".join(repr(basis) for basis in stated_bases)
            ambiguous = (
                RuleWarning(
                    code=WarningCode.OUT_OF_RANGE,
                    quantity=table_id,
                    message=(
                        f"{table_id} is named by pour time methods with different mass_basis "
                        f"({listed}); pour_time_definition was not given, so mass_basis was "
                        "not checked"
                    ),
                ),
            )
            stated_bases = ()
        checked = self._basis_warnings(
            table_id,
            chosen.entry_key,
            (
                (
                    "pour_time_definition",
                    tuple(m.id for m in methods),
                    query.pour_time_definition,
                ),
                ("mass_basis", stated_bases, query.mass_basis),
            ),
        )
        return checked + ambiguous

    def _parameter_result(
        self, parameter_id: str, entry: Parameter | Constant | ProjectOverride, query: ProfileQuery
    ) -> tuple[Result[float], Confidence]:
        if isinstance(entry, ProjectOverride):
            warnings: list[RuleWarning] = []
            if entry.source is None:
                warnings.append(
                    RuleWarning(
                        code=WarningCode.MISSING_SOURCE,
                        quantity=parameter_id,
                        value=entry.value,
                        message=(
                            f"{parameter_id} = {entry.value} is a project override without a "
                            f"source ({TODO_SOURCE})"
                        ),
                    )
                )
            if entry.confidence is Confidence.LOW:
                warnings.append(
                    RuleWarning(
                        code=WarningCode.LOW_CONFIDENCE,
                        quantity=parameter_id,
                        message=f"{parameter_id} is a project override of low confidence",
                    )
                )
            warnings.extend(self._override_basis_warnings(parameter_id, entry, query))
            keys = (entry.source.bibtex_key,) if entry.source is not None else ()
            result = Result[float](
                value=entry.value, unit=entry.unit, warnings=tuple(warnings), source_keys=keys
            )
            return result, entry.confidence
        if isinstance(entry, Constant):
            return entry.as_result(), entry.confidence
        assert self._profile is not None
        range_warning = entry.valid_range.check(entry.value, quantity=parameter_id)
        warnings = [
            *([] if range_warning is None else [range_warning]),
            *entry.provenance_warnings(parameter_id),
            *self._domain_warnings(entry.input_domain, query, parameter_id),
            *self._parameter_basis_warnings(parameter_id, entry, query),
            *self._missing_basis_warnings(parameter_id, entry),
        ]
        result = Result[float](
            value=entry.value,
            unit=entry.unit,
            warnings=tuple(warnings),
            source_keys=(self._profile.source_key(entry.entry_key), *entry.source_keys),
        )
        return result, entry.confidence

    # -- presets ----------------------------------------------------------------------------

    def _preset_applies(self, preset: Preset, query: ProfileQuery) -> bool:
        if query.system is not None and query.system != preset.system_type:
            return False
        if preset.mass_basis is not None and query.mass_basis not in (None, preset.mass_basis):
            return False
        return self._matches(preset.applies_to, query)

    def preset(
        self, preset_id: str, query: ProfileQuery
    ) -> Resolved[tuple[float, float, float]] | None:
        """Resolve a preset chosen by id: the profile's, else the public one, else ``None``.

        A preset that does not apply to the query (its ``applies_to``, or ``system_type``
        against the query's ``system``) is returned with an ``out_of_range`` warning (rule 11).
        """
        expanded = self.expand(query)
        candidates: list[tuple[ResolutionLayer, Preset]] = []
        own = self._profile.preset(preset_id) if self._profile is not None else None
        if own is not None:
            candidates.append((ResolutionLayer.PROFILE, own))
        public = next((p for p in self._public_presets if p.id == preset_id), None)
        if public is not None:
            candidates.append((ResolutionLayer.PUBLIC, public))
        if not candidates:
            return None
        layer, chosen = candidates[0]
        warnings = [
            *chosen.provenance_warnings(preset_id),
            *self._entry_basis_warnings(preset_id, chosen, expanded),
        ]
        if not self._preset_applies(chosen, expanded):
            warnings.append(
                RuleWarning(
                    code=WarningCode.OUT_OF_RANGE,
                    quantity=preset_id,
                    message=(
                        f"preset {preset_id} is for a {chosen.system_type} system with "
                        f"{chosen.applies_to.describe()}; the query does not match it"
                    ),
                )
            )
        keys = chosen.source_keys
        if layer is ResolutionLayer.PROFILE:
            assert self._profile is not None
            keys = (self._profile.source_key(chosen.entry_key), *keys)
        result = Result[tuple[float, float, float]](
            value=chosen.ratio,
            unit="1",
            warnings=(*warnings, *self._draft_warnings(preset_id)),
            source_keys=keys,
        )
        return Resolved(
            id=preset_id,
            result=result,
            layer=layer,
            confidence=chosen.confidence,
            entry=chosen,
            overridden=tuple(candidates[1:]),
        )

    def presets(self, query: ProfileQuery) -> tuple[Preset, ...]:
        """The presets that apply to a query: the profile's, then public ones it does not
        override by id.

        A preset whose ``mass_basis`` differs from the query's is left out. The list carries no
        warnings: one with ``mass_range_kg`` and no ``mass_basis``, or one with ``mass_basis``
        listed for a query without one, is not flagged here. Resolve the chosen preset with
        :meth:`preset` to get its warnings (rule 11).
        """
        expanded = self.expand(query)
        own = self._profile.presets if self._profile is not None else ()
        own_ids = {preset.id for preset in own}
        public = tuple(preset for preset in self._public_presets if preset.id not in own_ids)
        return tuple(preset for preset in (*own, *public) if self._preset_applies(preset, expanded))

    # -- tables -----------------------------------------------------------------------------

    def table_value(
        self, table_id: str, query: ProfileQuery, *, unit: str
    ) -> Resolved[float | None] | None:
        """Evaluate the most specific matching table at the query input it is defined over.

        Returns ``None`` when the profile has no matching table. Outside the table, or when
        the input is not given, the result has no value and an ``out_of_range`` warning. A
        mass-time chart is checked against the pour time method records that name it, like
        the coefficient s: the query's ``pour_time_definition`` must be one of them and its
        ``mass_basis`` that of the record (ADR 0016, ADR 0017 section 6); one not given is an
        ``out_of_range`` warning. So are more specific tables of the id left out only because
        the query gives no ``mass_kg``; the warning names them.

        Raises:
            ProfileResolutionError: if a matching table is not in ``unit`` (its ``y_unit``),
                the query is invalid, the profile is ambiguous for the query, or the query
                states another ``pour_time_definition`` or ``mass_basis`` than the chart.
        """
        if self._profile is None:
            return None
        expanded = self.expand(query)
        of_id = [table for table in self._profile.tables if table.id == table_id]
        matched = [table for table in of_id if self._matches(table.applies_to, expanded)]
        if not matched:
            return None
        for table in matched:
            if table.y_unit != unit:
                raise ProfileResolutionError(
                    f"{table_id} ({table.entry_key}) is given in {table.y_unit!r}, but {unit!r} "
                    "was asked for"
                )
        chosen, rest = self._most_specific(matched)
        at = expanded.inputs.get(chosen.x_quantity)
        if at is None:
            result = Result[float | None](
                value=None,
                unit=chosen.y_unit,
                warnings=(
                    RuleWarning(
                        code=WarningCode.OUT_OF_RANGE,
                        quantity=table_id,
                        valid_range=chosen.table().domain,
                        message=(
                            f"{table_id} is a table over {chosen.x_quantity}, which was not given"
                        ),
                    ),
                ),
            )
        else:
            result = chosen.table().evaluate_result(at, quantity=table_id)
        result = result.with_warnings(
            *self._chart_basis_warnings(table_id, chosen, expanded),
            *self._entry_basis_warnings(table_id, chosen, expanded),
            *self._less_specific_warnings(table_id, chosen, of_id, expanded),
            *chosen.provenance_warnings(table_id),
            *self._draft_warnings(table_id),
        ).with_source_keys(self._profile.source_key(chosen.entry_key), *chosen.source_keys)
        return Resolved(
            id=table_id,
            result=result,
            layer=ResolutionLayer.PROFILE,
            confidence=chosen.confidence,
            entry=chosen,
            overridden=tuple((ResolutionLayer.PROFILE, table) for table in rest),
        )

    def graded_value(
        self, table_id: str, *, grade: str, dimension_m: float, unit: str
    ) -> Resolved[float] | None:
        """Look up the value of ``grade`` at ``dimension_m`` in the graded table ``table_id``.

        Returns ``None`` when there is no profile or it has no graded table of that id. The
        value is that of the row whose half-open range holds the dimension; it is never
        interpolated or extrapolated (ADR 0017 section 2). It carries the provenance warnings
        of the table and, for a draft profile, a ``low_confidence`` warning.

        Raises:
            ProfileResolutionError: if ``dimension_m`` is not an int or a float that is finite
                and at least 0 (a bool, a str and an int too large for a float are not), the
                table is not in ``unit``, ``grade`` is not in the table, or the dimension is
                outside every row of that grade.
        """
        if not _is_finite_non_negative(dimension_m):
            raise ProfileResolutionError(
                f"dimension_m must be a finite number not below 0, not {_shown(dimension_m)}"
            )
        if self._profile is None:
            return None
        table = next((table for table in self._profile.graded_tables if table.id == table_id), None)
        if table is None:
            return None
        if table.unit != unit:
            raise ProfileResolutionError(
                f"{table_id} ({table.entry_key}) is given in {table.unit!r}, but {unit!r} was "
                "asked for"
            )
        rows = table.rows_of(grade)
        if not rows:
            raise ProfileResolutionError(
                f"{table_id}: grade {grade!r} is not in the table; its grades are "
                f"{', '.join(table.grades)}"
            )
        row = table.row(grade, dimension_m)
        if row is None:
            ranges = ", ".join(
                item.describe() for item in sorted(rows, key=lambda item: item.dimension_min_m)
            )
            raise ProfileResolutionError(
                f"{table_id}: dimension {dimension_m} m of grade {grade!r} is outside every row "
                f"({ranges}); a graded table is never extrapolated"
            )
        result = (
            Result[float](value=row.value, unit=table.unit)
            .with_warnings(*table.provenance_warnings(table_id), *self._draft_warnings(table_id))
            .with_source_keys(self._profile.source_key(table.entry_key), *table.source_keys)
        )
        return Resolved(
            id=table_id,
            result=result,
            layer=ResolutionLayer.PROFILE,
            confidence=table.confidence,
            entry=table,
        )

    # -- records and materials --------------------------------------------------------------

    def record(self, record_id: str) -> Record | None:
        """A record of the profile by id (catalog items and process records), or ``None``."""
        return self._profile.record(record_id) if self._profile is not None else None

    def records(self, kind: str) -> tuple[Record, ...]:
        """Every record of a kind in the profile."""
        return self._profile.records_of(kind) if self._profile is not None else ()

    @property
    def materials(self) -> MaterialRegistry | None:
        """The material registry: the profile's layered on the public one, or the public one."""
        return self._profile.materials if self._profile is not None else self._public_materials


# A helper of the loader and the checker, not in this module's __all__ (profile_check exports it).
# It is at the end of the module so that the line numbers docs/foundry-profile.md cites stay put.
def unexpected_profile_path_message(directory: Path, path: Path) -> str:
    """Why ``path``, one of :func:`unexpected_profile_paths`, is not loaded (without the path)."""
    if path.parent.relative_to(directory).as_posix() in SECTIONS:
        return (
            "is in a profile section but is not loaded "
            "(a data file there is named <name>.toml, with the suffix in lowercase)"
        )
    return "looks like profile data but is not in a profile section"


def _searched_paths(directory: Path, on_error: path_checks.PathReadErrorHandler) -> list[Path]:
    """Everything :func:`unexpected_profile_paths` looks at, sorted, as paths in the profile.

    :func:`profile_data_files` loads a section through a symbolic link at the section directory
    or at a directory above it (``catalogs/``), but :func:`path_checks.walk_directory` does not
    follow links. So each of these that is a link is walked too, from its path in the profile.
    A link below it is not followed (unless it is another of them), so a cycle of links ends.
    """
    found = list(
        path_checks.walk_directory(directory, skip=frozenset({MATERIALS_DIR}), on_error=on_error)
    )
    folders = {directory / name for section in SECTIONS for name in _with_parents(section)}
    for folder in sorted(folders):
        # is_directory comes first: it reports a path that cannot be checked.
        if path_checks.is_directory(folder, on_error=on_error) and folder.is_symlink():
            found.extend(path_checks.walk_directory(folder, on_error=on_error))
    return sorted(found)


def _with_parents(section: str) -> tuple[str, ...]:
    """The relative path ``section`` and those of the directories above it in the profile."""
    path = PurePosixPath(section)
    return tuple(str(part) for part in (path, *path.parents) if part.name)


def _raise_load_error(error: path_checks.PathReadError) -> None:
    """Raise a path the profile loader cannot read as its own error."""
    raise ProfileLoadError(error.path, error.message) from error


def _canonical_content(path: Path, content: dict[str, Any]) -> str:
    """:func:`canonical_json` of the content of the TOML file at ``path``.

    ``tomllib`` reads a hexadecimal, octal or binary integer of any length, but Python does not
    write one with more digits than ``sys.get_int_max_str_digits()`` as a decimal number.
    """
    try:
        return canonical_json(content)
    except ValueError as error:
        raise ProfileLoadError(path, invalid_value_message(error)) from error


def has_materials(directory: Path) -> bool:
    """Whether a profile has a ``materials/`` directory.

    Raises:
        ProfileLoadError: if that cannot be checked.
    """
    return path_checks.is_directory(directory / MATERIALS_DIR, on_error=_raise_load_error)


def _mass_keys(entry: Parameter | Preset | ProfileTable) -> tuple[str, ...]:
    """The keys of an entry that refer to a mass, so need its ``mass_basis``."""
    keys: list[str] = []
    if entry.applies_to.mass_range_kg is not None:
        keys.append("mass_range_kg")
    if isinstance(entry, Parameter) and "mass_kg" in (entry.input_domain or {}):
        keys.append("input_domain mass_kg")
    return tuple(keys)


def _check_mass_basis(entry: Parameter | Preset | ProfileTable, *, accepted: bool = False) -> None:
    """Accept ``mass_basis`` only on an entry with a mass key (or when ``accepted``, for s).

    Raises:
        ValueError: if the entry states ``mass_basis`` it has no use for.
    """
    if entry.mass_basis is not None and not accepted and not _mass_keys(entry):
        raise ValueError(
            f"mass_basis is accepted only for a parameter in {SQRT_MASS_COEFFICIENT_UNIT!r} or "
            "an entry with mass_range_kg in applies_to or mass_kg in input_domain"
        )


# The helpers of ProfileResolver.graded_value are at the end of the module so that the line
# numbers docs/foundry-profile.md cites stay put.
def _is_finite_non_negative(value: object) -> bool:
    """Whether ``value`` is an int or a float (not a bool) that is finite and at least 0.

    A str, a bool or any other type is not; nor is an int too large for a float, which
    ``math.isfinite`` would reject with an ``OverflowError`` rather than ``False``.
    """
    if isinstance(value, bool) or not isinstance(value, int | float):
        return False
    try:
        number = float(value)
    except OverflowError:
        return False
    return math.isfinite(number) and number >= 0.0


def _shown(value: object) -> str:
    """``value`` as an error message shows it: its repr, unless that is too long to make.

    The repr of an int with more digits than ``sys.get_int_max_str_digits()`` raises a
    ``ValueError``; such an int is described instead.
    """
    try:
        return repr(value)
    except ValueError:
        if isinstance(value, int):
            return "an int too large to show"
        raise
