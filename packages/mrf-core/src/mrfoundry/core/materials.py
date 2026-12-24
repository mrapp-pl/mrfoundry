"""Material and thermophysical data: the schema of ``data/materials/*.toml`` and a layered loader.

The format follows ADR 0010 and is described for users in ``data/materials/README.md``. In
short, one file holds one material (an alloy, a mold material or a metal-mold interface). Each
property is either a scalar (``[[properties]]``) or a table over temperature in K
(``[[tables]]``), and each entry records its origin, confidence and source.

Two layers are loaded: the public layer (``data/materials``, only fully referenced values) and an
optional user/foundry layer passed explicitly by the caller. The user layer may add materials and
override public ones per property; the resolved entry remembers what it overrode, so a report can
show it.

Rule 11 in AGENTS.md: a value of low confidence, from a default, or without a source yet carries a
warning, and a table is never extrapolated.
"""

import datetime
import math
import re
from collections.abc import Callable, Iterable, Iterator, Mapping
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Any, Final, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from mrfoundry.core.constants import (
    TODO_SOURCE,
    Confidence,
    SourceRef,
)
from mrfoundry.core.limit_text import outside_limit_texts
from mrfoundry.core.path_checks import (
    PathReadError,
    PathReadErrorHandler,
    directory_problem,
    is_directory,
    list_directory,
    walk_directory,
)
from mrfoundry.core.tables import PiecewiseLinearTable
from mrfoundry.core.tomlfile import load_toml_file
from mrfoundry.core.validity import Result, RuleWarning, ValidityRange, WarningCode

__all__ = [
    "CONFIDENCE_CEILINGS",
    "MATERIAL_FILE_SUFFIX",
    "MATERIAL_ORIGINS",
    "PROPERTY_CATALOG",
    "PROPERTY_CONFIDENCE_CEILINGS",
    "REQUIRED_METADATA",
    "UNLOADED_PATH_MESSAGE",
    "AlloyFamily",
    "Layer",
    "Material",
    "MaterialKind",
    "MaterialLoadError",
    "MaterialRegistry",
    "Origin",
    "PropertyForm",
    "PropertySpec",
    "ResolvedEntry",
    "ResolvedMaterial",
    "ScalarProperty",
    "TableProperty",
    "ThermalModel",
    "ValueDomain",
    "composition_sum_warning",
    "confidence_exceeds",
    "load_material_file",
    "load_materials",
    "lowest_confidence",
    "material_file_name",
    "material_files",
    "missing_metadata",
    "unloaded_layer_paths",
]

_ID_PATTERN: Final = r"^[a-z][a-z0-9_]*$"
_ELEMENT_PATTERN: Final = re.compile(r"^[A-Z][a-z]?$")
_DATE_PATTERN: Final = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")


class MaterialKind(StrEnum):
    """What a material file describes."""

    ALLOY = "alloy"
    MOLD = "mold"
    INTERFACE = "interface"


class AlloyFamily(StrEnum):
    """Alloy family. Rules and rule sets are keyed by family (ADR 0010, section 1)."""

    CAST_STEEL = "cast_steel"
    GRAY_IRON = "gray_iron"
    DUCTILE_IRON = "ductile_iron"
    ALUMINUM = "aluminum"
    OTHER = "other"


class Origin(StrEnum):
    """Where a value comes from.

    The first five are the origins of ADR 0010 (levels A-E of the literature review, most
    reliable first). The last three were added by ADR 0017 for foundry profile data; they are
    not ranked against the others; their confidence ceilings are in :data:`CONFIDENCE_CEILINGS`.
    """

    FOUNDRY_MEASUREMENT = "foundry_measurement"
    LAB_MEASUREMENT = "lab_measurement"
    CALPHAD = "calphad"
    LITERATURE = "literature"
    DEFAULT = "default"
    FOUNDRY_CALIBRATION = "foundry_calibration"
    """Fitted from the foundry's measured pours (ADR 0017 section 6); profile parameters only."""
    VENDOR_DOCUMENT = "vendor_document"
    """A manufacturer catalog, leaflet or data sheet; in material data only for mold materials."""
    FOUNDRY_PRACTICE = "foundry_practice"
    """A value used by decision, not by measurement (a ratio, a riser margin); profile only."""


class ThermalModel(StrEnum):
    """How an alloy describes the heat it releases: never both, so latent heat is counted once."""

    CP_LATENT = "cp_latent"
    ENTHALPY = "enthalpy"


class Layer(StrEnum):
    """The layer an entry was loaded from."""

    PUBLIC = "public"
    USER = "user"


class PropertyForm(StrEnum):
    """Whether a property is a scalar, a table over temperature, or may be either."""

    SCALAR = "scalar"
    TABLE = "table"
    EITHER = "either"


class ValueDomain(StrEnum):
    """The values a property can take by its definition (not a plausibility range from data).

    A value outside its domain is not a physical value of that quantity, so it is rejected at
    load. Ranges that need a source (typical values of a grade) are not checked here.
    """

    ANY = "any"
    """Any finite number, e.g. an enthalpy below its reference."""
    POSITIVE = "positive"
    """Strictly above zero: absolute temperatures, densities, heat capacities, conductivities."""
    FRACTION = "fraction"
    """A fraction from 0 to 1, both included: mass fractions, solid fraction."""
    FRACTION_BELOW_ONE = "fraction_below_one"
    """From 0 (included) to 1 (excluded): the solidification shrinkage (issue #720)."""

    def contains(self, value: float) -> bool:
        """Whether ``value`` lies in this domain."""
        if self is ValueDomain.POSITIVE:
            return value > 0.0
        if self is ValueDomain.FRACTION:
            return 0.0 <= value <= 1.0
        if self is ValueDomain.FRACTION_BELOW_ONE:
            return 0.0 <= value < 1.0
        return True

    def describe(self) -> str:
        """The domain in words, for error messages."""
        if self is ValueDomain.POSITIVE:
            return "above 0"
        if self is ValueDomain.FRACTION:
            return "from 0 to 1"
        if self is ValueDomain.FRACTION_BELOW_ONE:
            return "from 0 (included) to 1 (excluded)"
        return "any finite number"


@dataclass(frozen=True)
class PropertySpec:
    """A property the format knows: its SI unit, form, the kinds it applies to and qualifiers.

    ``qualifiers`` maps each required qualifier to its closed set of allowed values; ``None``
    means a free value checked elsewhere (an element symbol, a temperature). ``domain`` is the
    set of values the quantity can take by definition.
    """

    unit: str
    form: PropertyForm
    kinds: frozenset[MaterialKind]
    qualifiers: Mapping[str, frozenset[str] | None]
    domain: ValueDomain = ValueDomain.ANY


_ALLOY: Final = frozenset({MaterialKind.ALLOY})
_ALLOY_MOLD: Final = frozenset({MaterialKind.ALLOY, MaterialKind.MOLD})
_MOLD: Final = frozenset({MaterialKind.MOLD})
_INTERFACE: Final = frozenset({MaterialKind.INTERFACE})

CARBON_EQUIVALENT_DEFINITIONS: Final[frozenset[str]] = frozenset()
"""Allowed carbon equivalent definitions, each tied to a sourced equation in docs/theory.

Empty until the definitions are added with their sources (TODO(source), ADR 0010): until then a
carbon equivalent cannot be entered, because a value without its definition is ambiguous.
"""

_POSITIVE: Final = ValueDomain.POSITIVE
_FRACTION: Final = ValueDomain.FRACTION
_FRACTION_BELOW_ONE: Final = ValueDomain.FRACTION_BELOW_ONE

PROPERTY_CATALOG: Final[Mapping[str, PropertySpec]] = {
    "composition": PropertySpec("1", PropertyForm.SCALAR, _ALLOY, {"element": None}, _FRACTION),
    "carbon_equivalent": PropertySpec(
        "1", PropertyForm.SCALAR, _ALLOY, {"definition": CARBON_EQUIVALENT_DEFINITIONS}
    ),
    "liquidus_temperature_k": PropertySpec("K", PropertyForm.SCALAR, _ALLOY, {}, _POSITIVE),
    "solidus_temperature_k": PropertySpec("K", PropertyForm.SCALAR, _ALLOY, {}, _POSITIVE),
    "melting_temperature_k": PropertySpec("K", PropertyForm.SCALAR, _ALLOY, {}, _POSITIVE),
    "density_solid_kg_per_m3": PropertySpec(
        "kg/m3", PropertyForm.SCALAR, _ALLOY_MOLD, {"at_temperature_k": None}, _POSITIVE
    ),
    "density_liquid_kg_per_m3": PropertySpec(
        "kg/m3", PropertyForm.SCALAR, _ALLOY, {"at_temperature_k": None}, _POSITIVE
    ),
    # beta = (rho_s - rho_l)/rho_l or (rho_s - rho_l)/rho_s, positive for contraction; see the
    # catalog docstring. Expansion (beta < 0) is rejected until it is decided (issue #720).
    "solidification_shrinkage": PropertySpec(
        "1",
        PropertyForm.SCALAR,
        _ALLOY,
        {"definition": frozenset({"relative_to_liquid_density", "relative_to_solid_density"})},
        _FRACTION_BELOW_ONE,
    ),
    "pattern_allowance": PropertySpec("1", PropertyForm.SCALAR, _ALLOY, {}),
    "density_kg_per_m3": PropertySpec("kg/m3", PropertyForm.TABLE, _ALLOY_MOLD, {}, _POSITIVE),
    "specific_heat_j_per_kg_k": PropertySpec(
        "J/(kg*K)", PropertyForm.TABLE, _ALLOY_MOLD, {}, _POSITIVE
    ),
    # Enthalpy is zero at the reference temperature and negative below it.
    "enthalpy_j_per_kg": PropertySpec("J/kg", PropertyForm.TABLE, _ALLOY, {}),
    "latent_heat_j_per_kg": PropertySpec("J/kg", PropertyForm.SCALAR, _ALLOY, {}, _POSITIVE),
    "solid_fraction": PropertySpec(
        "1", PropertyForm.TABLE, _ALLOY, {"basis": frozenset({"mass", "volume"})}, _FRACTION
    ),
    "thermal_conductivity_w_per_m_k": PropertySpec(
        "W/(m*K)", PropertyForm.TABLE, _ALLOY_MOLD, {}, _POSITIVE
    ),
    "critical_liquid_fraction": PropertySpec(
        "1",
        PropertyForm.SCALAR,
        _ALLOY,
        {
            "refers_to": frozenset({"liquid_fraction", "solid_fraction"}),
            "feeding_mode": frozenset({"mass", "interdendritic"}),
        },
        _FRACTION,
    ),
    "liquid_dynamic_viscosity_pa_s": PropertySpec(
        "Pa*s", PropertyForm.SCALAR, _ALLOY, {}, _POSITIVE
    ),
    "moisture_mass_fraction": PropertySpec("1", PropertyForm.SCALAR, _MOLD, {}, _FRACTION),
    "binder_mass_fraction": PropertySpec("1", PropertyForm.SCALAR, _MOLD, {}, _FRACTION),
    "heat_transfer_coefficient_w_per_m2_k": PropertySpec(
        "W/(m2*K)", PropertyForm.EITHER, _INTERFACE, {}, _POSITIVE
    ),
}
"""Every property the format accepts (ADR 0010, section 1). New properties are added by PR.

``melting_temperature_k`` is for an alloy of the ``cp_latent`` model that freezes at one
temperature (a pure metal or a eutectic): the solid fraction is 0 above it and 1 below it, and all
latent heat is released at it (ADR 0014, section 1). It replaces the ``solid_fraction`` table,
which cannot hold a jump because its temperatures increase strictly.

``solidification_shrinkage`` is the relative volume change on solidification, written with the
solid density rho_s and the liquid density rho_l, positive for contraction (issue #720):

- ``definition = "relative_to_liquid_density"``: beta_liquid = (rho_s - rho_l) / rho_l;
- ``definition = "relative_to_solid_density"``: beta_solid = (rho_s - rho_l) / rho_s.

A volume shrinkage given in a source as (V_l - V_s) / V_l equals (rho_s - rho_l) / rho_s, so it
is ``relative_to_solid_density``. Both are checked to lie from 0 (included) to 1 (excluded), so
a value typed in percent (3.0 for 3 %) is rejected. A negative shrinkage (expansion, as in some
graphitic irons) is rejected by that range too, until it is decided separately.

``heat_transfer_coefficient_w_per_m2_k`` (the IHTC) is a calibrated parameter: from literature
its confidence is capped at low (:data:`PROPERTY_CONFIDENCE_CEILINGS`) until the foundry
calibrates it. TODO(source): which temperature the axis of an IHTC table refers to (the casting
surface, the mold surface or the interface) is not settled yet and needs a source (issue #720).
"""

_THERMAL_CP_LATENT: Final = frozenset(
    {
        "specific_heat_j_per_kg_k",
        "latent_heat_j_per_kg",
        "solid_fraction",
        "melting_temperature_k",
    }
)
_THERMAL_ENTHALPY: Final = frozenset({"enthalpy_j_per_kg"})

REQUIRED_METADATA: Final[Mapping[Origin, tuple[str, ...]]] = {
    Origin.FOUNDRY_MEASUREMENT: ("method", "instrument", "date", "sample_reference"),
    Origin.LAB_MEASUREMENT: ("method", "laboratory", "instrument", "date"),
    Origin.CALPHAD: (
        "software",
        "software_version",
        "database",
        "database_version",
        "license",
        "composition_reference",
    ),
    Origin.LITERATURE: ("source",),
    Origin.DEFAULT: ("source", "reason"),
    Origin.FOUNDRY_CALIBRATION: (
        "method",
        "date",
        "author",
        "dataset",
        "sample_count",
        "spread",
        "input_domain",
        "pour_time_definition",
    ),
    Origin.VENDOR_DOCUMENT: ("manufacturer", "document_title", "source"),
    Origin.FOUNDRY_PRACTICE: ("author", "date", "reason"),
}
"""Metadata each origin requires (ADR 0010 section 3, ADR 0017 section 2).

``vendor_document`` also needs ``document_version`` or ``date``, and a calibrated pour time
coefficient also needs ``mass_basis``: see :func:`missing_metadata`.
"""

MATERIAL_ORIGINS: Final = frozenset(Origin) - {Origin.FOUNDRY_CALIBRATION, Origin.FOUNDRY_PRACTICE}
"""Origins a material entry may have. Calibrated and chosen values are process data (ADR 0017)."""


def missing_metadata(origin: Origin, present: Callable[[str], bool]) -> tuple[str, ...]:
    """Return the metadata ``origin`` requires that ``present`` reports as missing.

    Args:
        origin: the origin of the entry.
        present: tells whether the entry has a value for a metadata field name.
    """
    missing = [name for name in REQUIRED_METADATA[origin] if not present(name)]
    if origin is Origin.VENDOR_DOCUMENT and not present("document_version") and not present("date"):
        missing.append("document_version or date")
    return tuple(missing)


_CONFIDENCE_RANK: Final = {Confidence.LOW: 0, Confidence.MEDIUM: 1, Confidence.HIGH: 2}

CONFIDENCE_CEILINGS: Final[Mapping[Origin, Confidence]] = {
    Origin.FOUNDRY_MEASUREMENT: Confidence.HIGH,
    Origin.LAB_MEASUREMENT: Confidence.HIGH,
    Origin.CALPHAD: Confidence.MEDIUM,
    Origin.LITERATURE: Confidence.HIGH,
    Origin.DEFAULT: Confidence.LOW,
    Origin.FOUNDRY_CALIBRATION: Confidence.MEDIUM,
    Origin.VENDOR_DOCUMENT: Confidence.MEDIUM,
    Origin.FOUNDRY_PRACTICE: Confidence.MEDIUM,
}
"""Highest confidence an origin allows (ADR 0010 section 3, ADR 0017 section 2). A reviewer
judges within it. ``foundry_calibration`` stays at medium, like ``foundry_practice``, until a
criterion on sample count and spread is set (issue #1056)."""


PROPERTY_CONFIDENCE_CEILINGS: Final[Mapping[tuple[str, Origin], Confidence]] = {
    ("heat_transfer_coefficient_w_per_m2_k", Origin.LITERATURE): Confidence.LOW,
}
"""Lower ceilings for one property from one origin, on top of :data:`CONFIDENCE_CEILINGS`.

The IHTC is a calibrated parameter (ADR 0010 section 1): a literature value is low confidence
until the foundry calibrates it, so every result that uses it carries a ``low_confidence``
warning (issue #720)."""


def confidence_exceeds(confidence: Confidence, ceiling: Confidence) -> bool:
    """Whether ``confidence`` is above ``ceiling``."""
    return _CONFIDENCE_RANK[confidence] > _CONFIDENCE_RANK[ceiling]


_CALPHAD_LOW_FAMILIES: Final = frozenset({AlloyFamily.GRAY_IRON, AlloyFamily.DUCTILE_IRON})


def lowest_confidence(confidences: Iterable[Confidence]) -> Confidence:
    """Return the lowest of ``confidences``: a result is as trustworthy as its weakest input.

    Raises:
        ValueError: if ``confidences`` is empty.
    """
    ordered = sorted(confidences, key=_CONFIDENCE_RANK.__getitem__)
    if not ordered:
        raise ValueError("at least one confidence is needed")
    return ordered[0]


def _not_blank(value: str | None, field: str) -> str | None:
    if value is not None and not value.strip():
        raise ValueError(f"{field} must not be blank")
    return value


def _require_number(value: object, field: str) -> object:
    """Reject anything but a TOML integer or float before pydantic's lax coercion.

    Without this, ``true`` would load as 1.0 and ``"500"`` as 500.0.
    """
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise ValueError(f"{field} must be a number, not {value!r}")
    return value


def _check_domain(prop: str, values: Iterable[float]) -> None:
    domain = PROPERTY_CATALOG[prop].domain
    for value in values:
        if not domain.contains(value):
            raise ValueError(f"{prop} must be {domain.describe()}, not {value}")


class _Entry(BaseModel):
    """Fields shared by scalar properties and tables: identity, qualifiers and provenance."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    prop: str = Field(alias="property")
    """The property id, written ``property = "..."`` in TOML."""
    unit: str
    description: str = Field(min_length=1)
    confidence: Confidence
    origin: Origin
    source: SourceRef | Literal["TODO(source)"] | None = None

    # Qualifiers (ADR 0010, section 2). Which ones are required depends on the property.
    element: str | None = None
    definition: str | None = None
    basis: str | None = None
    refers_to: str | None = None
    feeding_mode: str | None = None
    at_temperature_k: float | None = None

    # Provenance metadata (ADR 0010, section 3).
    method: str | None = None
    instrument: str | None = None
    laboratory: str | None = None
    cup_type: str | None = None
    date: str | None = None
    sample_reference: str | None = None
    software: str | None = None
    software_version: str | None = None
    database: str | None = None
    database_version: str | None = None
    license: str | None = None
    composition_reference: str | None = None
    reason: str | None = None
    manufacturer: str | None = None
    document_title: str | None = None
    document_version: str | None = None
    notes: str | None = None

    @field_validator(
        "description",
        "element",
        "definition",
        "basis",
        "refers_to",
        "feeding_mode",
        "method",
        "instrument",
        "laboratory",
        "cup_type",
        "date",
        "sample_reference",
        "software",
        "software_version",
        "database",
        "database_version",
        "license",
        "composition_reference",
        "reason",
        "manufacturer",
        "document_title",
        "document_version",
        "notes",
    )
    @classmethod
    def _strings_not_blank(cls, value: str | None, info: Any) -> str | None:
        return _not_blank(value, info.field_name)

    @field_validator("date", mode="before")
    @classmethod
    def _date_from_toml(cls, value: object) -> object:
        # A TOML local date (date = 2026-01-31) arrives as datetime.date; keep the ISO string.
        if isinstance(value, datetime.datetime):
            raise ValueError("date must be a calendar date (YYYY-MM-DD), not a date and time")
        if isinstance(value, datetime.date):
            return value.isoformat()
        return value

    @field_validator("date")
    @classmethod
    def _iso_calendar_date(cls, value: str | None) -> str | None:
        if value is None:
            return None
        valid = _DATE_PATTERN.match(value) is not None
        if valid:
            try:
                datetime.date.fromisoformat(value)
            except ValueError:
                valid = False
        if not valid:
            raise ValueError(f"date {value!r} is not an ISO 8601 calendar date (YYYY-MM-DD)")
        return value

    @field_validator("prop")
    @classmethod
    def _known_property(cls, name: str) -> str:
        if name not in PROPERTY_CATALOG:
            raise ValueError(f"unknown property {name!r}; known: {', '.join(PROPERTY_CATALOG)}")
        return name

    @field_validator("at_temperature_k", mode="before")
    @classmethod
    def _temperature_is_number(cls, value: object) -> object:
        return None if value is None else _require_number(value, "at_temperature_k")

    @field_validator("at_temperature_k")
    @classmethod
    def _positive_temperature(cls, value: float | None) -> float | None:
        if value is not None and not (math.isfinite(value) and value > 0.0):
            raise ValueError("at_temperature_k must be a finite temperature above 0 K")
        return value

    @model_validator(mode="after")
    def _check_entry(self) -> Self:
        spec = PROPERTY_CATALOG[self.prop]
        if self.unit != spec.unit:
            raise ValueError(f"{self.prop} must be given in {spec.unit!r}, not {self.unit!r}")
        all_qualifiers = ("element", "definition", "basis", "refers_to", "feeding_mode")
        for name in (*all_qualifiers, "at_temperature_k"):
            value = getattr(self, name)
            if name in spec.qualifiers:
                if value is None:
                    raise ValueError(f"{self.prop} needs the qualifier {name!r}")
                allowed = spec.qualifiers[name]
                if allowed is not None and value not in allowed:
                    choices = ", ".join(sorted(allowed)) or "none defined yet (TODO(source))"
                    raise ValueError(f"{name} = {value!r} is not allowed; allowed: {choices}")
            elif value is not None:
                raise ValueError(f"{self.prop} does not take the qualifier {name!r}")
        if self.element is not None and not _ELEMENT_PATTERN.match(self.element):
            raise ValueError(f"element {self.element!r} is not a chemical symbol")
        if self.origin not in MATERIAL_ORIGINS:
            raise ValueError(
                f"origin {self.origin.value!r} is for foundry profile process data, not for "
                "material properties"
            )
        for field in missing_metadata(self.origin, lambda name: getattr(self, name) is not None):
            raise ValueError(f"origin {self.origin.value!r} needs {field!r}")
        ceiling = CONFIDENCE_CEILINGS[self.origin]
        if confidence_exceeds(self.confidence, ceiling):
            raise ValueError(
                f"confidence {self.confidence.value!r} is above the ceiling {ceiling.value!r} "
                f"for origin {self.origin.value!r}"
            )
        property_ceiling = PROPERTY_CONFIDENCE_CEILINGS.get((self.prop, self.origin))
        if property_ceiling is not None and confidence_exceeds(self.confidence, property_ceiling):
            raise ValueError(
                f"confidence {self.confidence.value!r} is above the ceiling "
                f"{property_ceiling.value!r} for {self.prop} with origin {self.origin.value!r}: "
                "a calibrated parameter stays low confidence until the foundry calibrates it"
            )
        return self

    @property
    def key(self) -> tuple[str, ...]:
        """What identifies the entry inside a material: the property and its qualifiers."""
        qualifiers = PROPERTY_CATALOG[self.prop].qualifiers
        return (self.prop, *(f"{name}={getattr(self, name)}" for name in sorted(qualifiers)))

    @property
    def needs_source(self) -> bool:
        """Whether the source is still ``TODO(source)``."""
        return self.source == TODO_SOURCE

    @property
    def source_keys(self) -> tuple[str, ...]:
        """BibTeX keys this entry cites."""
        return (self.source.bibtex_key,) if isinstance(self.source, SourceRef) else ()

    def warnings(self, *, material_id: str) -> tuple[RuleWarning, ...]:
        """Warnings any result using this entry must carry (rule 11)."""
        quantity = f"{material_id}.{self.prop}"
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


class ScalarProperty(_Entry):
    """One scalar property value with its validity range."""

    value: float
    valid_range: ValidityRange

    @field_validator("value", mode="before")
    @classmethod
    def _value_is_number(cls, value: object) -> object:
        return _require_number(value, "value")

    @field_validator("valid_range", mode="before")
    @classmethod
    def _range_bounds_are_numbers(cls, value: object) -> object:
        if isinstance(value, Mapping):
            for bound in ("min", "max"):
                if bound in value:
                    _require_number(value[bound], f"valid_range {bound}")
        return value

    @field_validator("value")
    @classmethod
    def _value_finite(cls, value: float) -> float:
        if not math.isfinite(value):
            raise ValueError("value must be finite")
        return value

    @model_validator(mode="after")
    def _check_scalar(self) -> Self:
        if PROPERTY_CATALOG[self.prop].form is PropertyForm.TABLE:
            raise ValueError(f"{self.prop} is a table over temperature; use [[tables]]")
        if self.valid_range.unit != self.unit:
            raise ValueError(
                f"valid_range unit {self.valid_range.unit!r} differs from unit {self.unit!r}"
            )
        if not self.valid_range.contains(self.value):
            raise ValueError(
                f"value {self.value} is outside its own valid_range "
                f"{self.valid_range.format_bounds()}"
            )
        _check_domain(self.prop, (self.value,))
        return self


class TableProperty(_Entry):
    """A property tabulated over temperature in K, interpolated linearly, never extrapolated."""

    temperature_k: tuple[float, ...] = Field(min_length=2)
    values: tuple[float, ...] = Field(min_length=2)

    @field_validator("temperature_k", "values", mode="before")
    @classmethod
    def _numbers(cls, values: object) -> object:
        if isinstance(values, list | tuple):
            for value in values:
                if isinstance(value, bool) or not isinstance(value, int | float):
                    raise ValueError("every point must be a number")
        return values

    @model_validator(mode="after")
    def _check_table(self) -> Self:
        if PROPERTY_CATALOG[self.prop].form is PropertyForm.SCALAR:
            raise ValueError(f"{self.prop} is a scalar; use [[properties]]")
        if self.temperature_k[0] <= 0.0:
            raise ValueError("temperature_k must be above 0 K")
        self.table()  # validates lengths, finiteness and strictly increasing temperatures
        _check_domain(self.prop, self.values)
        return self

    def table(self) -> PiecewiseLinearTable:
        """The points as a :class:`PiecewiseLinearTable` over temperature in K."""
        try:
            return PiecewiseLinearTable.from_points(
                self.temperature_k, self.values, x_unit="K", y_unit=self.unit
            )
        except ValidationError as error:
            raise ValueError(_format_validation_error(error)) from None


class Material(BaseModel):
    """The top level of one ``data/materials/*.toml`` file: one material."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str = Field(pattern=_ID_PATTERN)
    kind: MaterialKind
    description: str = Field(min_length=1)
    designation: str | None = None
    standard: str | None = None
    family: AlloyFamily | None = None
    alloy_id: str | None = Field(default=None, pattern=_ID_PATTERN)
    mold_id: str | None = Field(default=None, pattern=_ID_PATTERN)
    binder: str | None = None
    thermal_model: ThermalModel | None = None
    reference_temperature_k: float | None = None
    properties: tuple[ScalarProperty, ...] = ()
    tables: tuple[TableProperty, ...] = ()

    @field_validator("description", "designation", "standard", "binder")
    @classmethod
    def _strings_not_blank(cls, value: str | None, info: Any) -> str | None:
        return _not_blank(value, info.field_name)

    @field_validator("reference_temperature_k", mode="before")
    @classmethod
    def _reference_is_number(cls, value: object) -> object:
        return None if value is None else _require_number(value, "reference_temperature_k")

    @model_validator(mode="after")
    def _check_material(self) -> Self:
        is_alloy = self.kind is MaterialKind.ALLOY
        if is_alloy and self.family is None:
            raise ValueError("an alloy needs a family")
        if not is_alloy and self.family is not None:
            raise ValueError(f"a {self.kind.value} material has no family")
        is_interface = self.kind is MaterialKind.INTERFACE
        pair = (self.alloy_id is not None, self.mold_id is not None)
        if pair != (is_interface, is_interface):
            raise ValueError("alloy_id and mold_id are required for, and only for, an interface")
        if self.binder is not None and self.kind is not MaterialKind.MOLD:
            raise ValueError("binder applies only to a mold material")
        if self.thermal_model is not None and not is_alloy:
            raise ValueError("thermal_model applies only to an alloy")
        self._check_entries()
        self._check_thermal_model()
        self._check_freezing_range()
        return self

    def _check_freezing_range(self) -> None:
        scalars = {entry.prop: entry.value for entry in self.properties}
        liquidus = scalars.get("liquidus_temperature_k")
        solidus = scalars.get("solidus_temperature_k")
        # Equal temperatures are allowed: a pure metal or a eutectic freezes at one temperature.
        if liquidus is not None and solidus is not None and solidus > liquidus:
            raise ValueError(
                f"solidus_temperature_k {solidus} K is above liquidus_temperature_k {liquidus} K"
            )
        melting = scalars.get("melting_temperature_k")
        if melting is None:
            return
        # All liquid above the melting temperature and all solid below it: by definition the
        # liquidus and the solidus are that temperature, so no tolerance is needed.
        for name, value in (
            ("liquidus_temperature_k", liquidus),
            ("solidus_temperature_k", solidus),
        ):
            if value is not None and value != melting:
                raise ValueError(
                    f"{name} {value} K differs from melting_temperature_k {melting} K; an alloy "
                    "that freezes at one temperature has its liquidus and solidus there (give "
                    f"the same value or leave {name} out; override a {name} of the public layer "
                    "together with melting_temperature_k)"
                )

    def _check_entries(self) -> None:
        if not self.entries:
            raise ValueError("a material needs at least one property or table")
        seen: set[tuple[str, ...]] = set()
        for entry in self.entries:
            spec = PROPERTY_CATALOG[entry.prop]
            if self.kind not in spec.kinds:
                raise ValueError(f"{entry.prop} does not apply to a {self.kind.value}")
            if entry.origin is Origin.VENDOR_DOCUMENT and self.kind is not MaterialKind.MOLD:
                raise ValueError(
                    f"{entry.prop}: origin 'vendor_document' is accepted only for mold materials "
                    "(sleeves and chills, ADR 0017)"
                )
            if (
                entry.origin is Origin.CALPHAD
                and self.family in _CALPHAD_LOW_FAMILIES
                and entry.confidence is not Confidence.LOW
            ):
                raise ValueError(
                    f"{entry.prop}: CALPHAD values for {self.family} are low confidence "
                    "(no undercooling or graphitization)"
                )
            if entry.key in seen:
                raise ValueError(f"{' '.join(entry.key)} is given more than once")
            seen.add(entry.key)

    def _check_thermal_model(self) -> None:
        # Only an alloy releases latent heat, so only an alloy declares a thermal model. A mold
        # material's c_p(T) is sensible heat alone (ADR 0010 section 1): it takes no model and
        # cannot count latent heat twice.
        if self.kind is MaterialKind.ALLOY:
            self._check_alloy_thermal_entries()
        needs_reference = self.thermal_model is ThermalModel.ENTHALPY
        if needs_reference != (self.reference_temperature_k is not None):
            raise ValueError(
                "reference_temperature_k is required for, and only for, thermal_model 'enthalpy'"
            )
        if self.reference_temperature_k is not None and not (
            math.isfinite(self.reference_temperature_k) and self.reference_temperature_k > 0.0
        ):
            raise ValueError("reference_temperature_k must be a finite temperature above 0 K")
        enthalpy = next((table for table in self.tables if table.prop in _THERMAL_ENTHALPY), None)
        if enthalpy is not None and self.reference_temperature_k is not None:
            _check_enthalpy_table(enthalpy, self.reference_temperature_k)

    def _check_alloy_thermal_entries(self) -> None:
        names = {entry.prop for entry in self.entries}
        uses_cp = bool(names & _THERMAL_CP_LATENT)
        uses_enthalpy = bool(names & _THERMAL_ENTHALPY)
        if uses_cp and uses_enthalpy:
            raise ValueError(
                "give either specific heat, latent heat and solid fraction or melting temperature "
                "(cp_latent) or an enthalpy table (enthalpy), not both: latent heat would be "
                "counted twice"
            )
        if {"solid_fraction", "melting_temperature_k"} <= names:
            raise ValueError(
                "give either melting_temperature_k or a solid_fraction table, not both: each says "
                "where the latent heat is released; an alloy described the other way than in the "
                "public layer needs its own id"
            )
        if (uses_cp or uses_enthalpy) and self.thermal_model is None:
            raise ValueError("thermal properties need thermal_model = 'cp_latent' or 'enthalpy'")
        if self.thermal_model is ThermalModel.CP_LATENT and uses_enthalpy:
            raise ValueError("thermal_model 'cp_latent' does not take an enthalpy table")
        if self.thermal_model is ThermalModel.ENTHALPY and uses_cp:
            raise ValueError(
                "thermal_model 'enthalpy' does not take specific heat, latent heat, solid "
                "fraction or melting temperature"
            )

    @property
    def entries(self) -> tuple[ScalarProperty | TableProperty, ...]:
        """Scalar properties and tables together."""
        return (*self.properties, *self.tables)


_COMPOSITION: Final = "composition"


def composition_sum_warning(material: Material) -> RuleWarning | None:
    """An ``out_of_range`` warning when the mass fractions of ``material`` sum above 1.

    Mass fractions cannot sum above 1, but a rounded analysis may, so this is a warning with the
    sum, never an error, and no tolerance is applied (issue #720). A sum well above 1 often means
    a value entered in wt% instead of as a mass fraction (rule 1). Returns ``None`` when the sum
    is at most 1 or the material has no composition.
    """
    fractions = [entry.value for entry in material.properties if entry.prop == _COMPOSITION]
    if not fractions:
        return None
    total = math.fsum(fractions)
    if total <= 1.0:
        return None
    total_text, _ = outside_limit_texts(total, 1.0, side="above", value_spec=".12g")
    quantity = f"{material.id}.{_COMPOSITION}"
    return RuleWarning(
        code=WarningCode.OUT_OF_RANGE,
        quantity=quantity,
        value=total,
        valid_range=ValidityRange(min=0.0, max=1.0, unit="1"),
        message=(
            f"the mass fractions of {quantity} sum to {total_text}, above 1; check for a value "
            "entered in wt% instead of as a mass fraction"
        ),
    )


def _check_enthalpy_table(table: TableProperty, reference_temperature_k: float) -> None:
    """The enthalpy table must rise with temperature and be zero at its reference temperature.

    The slope of H(T) is the specific heat, which is above 0, so H rises strictly. The reference
    must be one of the table's points with H = 0 there: a zero between two points would depend on
    rounding, and a point at the zero crossing does not change the interpolated curve.
    """
    pairs = zip(table.values, table.values[1:], strict=False)
    if not all(later > earlier for earlier, later in pairs):
        raise ValueError(
            "enthalpy_j_per_kg must increase strictly with temperature "
            "(its slope is the specific heat, which is above 0)"
        )
    points = dict(zip(table.temperature_k, table.values, strict=True))
    if reference_temperature_k not in points:
        raise ValueError(
            f"reference_temperature_k {reference_temperature_k} K is not a point of the "
            f"enthalpy_j_per_kg table ({table.temperature_k[0]} to {table.temperature_k[-1]} K); "
            "the table needs the point where H = 0"
        )
    at_reference = points[reference_temperature_k]
    if at_reference != 0.0:
        raise ValueError(
            f"enthalpy_j_per_kg is {at_reference} J/kg at reference_temperature_k "
            f"{reference_temperature_k} K; it must be 0 there"
        )


class MaterialLoadError(Exception):
    """A material file cannot be read, parsed or validated, or layers are inconsistent."""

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


def load_material_file(path: Path) -> Material:
    """Load and validate one material TOML file.

    The file must be UTF-8 without a byte order mark, as TOML requires
    (:mod:`mrfoundry.core.tomlfile`).

    Raises:
        MaterialLoadError: if the file cannot be read, is not valid UTF-8, starts with a UTF-8
            byte order mark, is not valid TOML, or fails the schema.
    """
    raw = load_toml_file(path, MaterialLoadError)
    try:
        return Material.model_validate(raw)
    except ValidationError as error:
        raise MaterialLoadError(path, _format_validation_error(error)) from error


@dataclass(frozen=True)
class ResolvedEntry:
    """An entry after layering: the one in use, its layer and the public entry it overrode."""

    entry: ScalarProperty | TableProperty
    layer: Layer
    path: Path
    overridden: ScalarProperty | TableProperty | None = None


@dataclass(frozen=True)
class ResolvedMaterial:
    """A material with every property resolved across the layers."""

    material: Material
    entries: Mapping[tuple[str, ...], ResolvedEntry]

    @property
    def id(self) -> str:
        """The material id."""
        return self.material.id

    def find(self, prop: str, **qualifiers: str | float) -> ResolvedEntry | None:
        """Return the resolved entry of ``prop`` with exactly these qualifiers, or ``None``."""
        spec = PROPERTY_CATALOG.get(prop)
        if spec is None:
            raise KeyError(f"unknown property {prop!r}")
        if set(qualifiers) != set(spec.qualifiers):
            raise KeyError(f"{prop} is identified by the qualifiers {sorted(spec.qualifiers)}")
        normalized = {
            name: float(value) if name == "at_temperature_k" else value
            for name, value in qualifiers.items()
        }
        key = (prop, *(f"{name}={normalized[name]}" for name in sorted(spec.qualifiers)))
        return self.entries.get(key)

    def _require(self, prop: str, qualifiers: Mapping[str, str | float]) -> ResolvedEntry:
        resolved = self.find(prop, **qualifiers)
        if resolved is None:
            raise KeyError(f"material {self.id!r} has no {prop} {dict(qualifiers) or ''}".strip())
        return resolved

    def scalar(self, prop: str, **qualifiers: str | float) -> Result[float]:
        """Return a scalar property as a :class:`Result`, with its warnings and sources.

        A ``composition`` result also carries the warning of :func:`composition_sum_warning`
        when the material's mass fractions sum above 1.

        Raises:
            KeyError: if the material has no such property, or it is a table.
        """
        entry = self._require(prop, qualifiers).entry
        if not isinstance(entry, ScalarProperty):
            raise KeyError(f"{prop} of {self.id!r} is a table; use at_temperature()")
        warnings = entry.warnings(material_id=self.id)
        if prop == _COMPOSITION:
            composition_sum = composition_sum_warning(self.material)
            if composition_sum is not None:
                warnings = (*warnings, composition_sum)
        return Result[float](
            value=entry.value,
            unit=entry.unit,
            warnings=warnings,
            source_keys=entry.source_keys,
        )

    def at_temperature(
        self, prop: str, temperature_k: float, **qualifiers: str | float
    ) -> Result[float | None]:
        """Evaluate a tabulated property at ``temperature_k``.

        Outside the table the result has no value and an ``out_of_range`` warning.

        A property of the ``either`` form may be stored as a scalar (a value that does not depend
        on temperature). Such a scalar is returned as it is for any finite ``temperature_k``
        above 0 K: its ``valid_range`` bounds the value itself, not the temperature, and was
        checked when the file was loaded, so the result carries the entry's provenance warnings
        only. A temperature that is not finite or not above 0 K is a bad input, as it is for a
        table: the result has no value and a ``non_finite`` or ``out_of_range`` warning.

        Raises:
            KeyError: if the material has no such property, or the property is always a scalar
                (a liquidus, or a density given at its ``at_temperature_k``): returning it for
                any requested temperature would hide the mismatch (rule 11). Use
                :meth:`scalar` for those.
        """
        entry = self._require(prop, qualifiers).entry
        if PROPERTY_CATALOG[prop].form is PropertyForm.SCALAR:
            raise KeyError(
                f"{prop} of {self.id!r} is a scalar, not a table over temperature; use scalar()"
            )
        warnings = entry.warnings(material_id=self.id)
        quantity = f"{self.id}.{prop}"
        if isinstance(entry, TableProperty):
            result = entry.table().evaluate_result(temperature_k, quantity=quantity)
        elif math.isfinite(temperature_k) and temperature_k > 0.0:
            result = Result[float | None](value=entry.value, unit=entry.unit)
        else:
            # Not a temperature at all. The table branch answers these inputs with no value and
            # a warning, so the scalar does too: the form in the data file must not decide
            # whether a bad input is reported (rule 11).
            finite = math.isfinite(temperature_k)
            warning = RuleWarning(
                code=WarningCode.OUT_OF_RANGE if finite else WarningCode.NON_FINITE,
                quantity=quantity,
                value=temperature_k,
                message=(
                    f"{quantity} was asked at {temperature_k} K, which is not a finite "
                    "temperature above 0 K; no value is returned"
                ),
            )
            result = Result[float | None](value=None, unit=entry.unit, warnings=(warning,))
        return result.with_warnings(*warnings).with_source_keys(*entry.source_keys)

    def confidence(self) -> Confidence:
        """The lowest confidence of the material's resolved entries."""
        return lowest_confidence(resolved.entry.confidence for resolved in self.entries.values())


class MaterialRegistry(Mapping[str, ResolvedMaterial]):
    """Read-only mapping from material id to :class:`ResolvedMaterial`."""

    def __init__(self, materials: Mapping[str, ResolvedMaterial]) -> None:
        self._materials = dict(materials)

    def __getitem__(self, material_id: str) -> ResolvedMaterial:
        return self._materials[material_id]

    def __iter__(self) -> Iterator[str]:
        return iter(self._materials)

    def __len__(self) -> int:
        return len(self._materials)


def material_file_name(material_id: str) -> str:
    """The file name a material must have in a layer directory: ``<id>.toml``."""
    return f"{material_id}{MATERIAL_FILE_SUFFIX}"


MATERIAL_FILE_SUFFIX: Final = ".toml"
"""The suffix of a material file, in lowercase."""

UNLOADED_PATH_MESSAGE: Final = (
    "looks like material data but is not a material file of this layer: material files must "
    f"lie directly in the layer directory and end in {MATERIAL_FILE_SUFFIX!r} (lowercase)"
)


def material_files(
    directory: Path, *, on_error: PathReadErrorHandler | None = None
) -> tuple[Path, ...]:
    """The material files of a layer directory: ``*.toml`` directly in it, sorted.

    Raises:
        mrfoundry.core.path_checks.PathReadError: if the directory cannot be listed. With
            ``on_error`` the error goes there instead, and there are no files.
    """
    # Like Path.glob, Path.match ignores case on Windows only.
    return tuple(
        path
        for path in list_directory(directory, on_error=on_error)
        if path.match(f"*{MATERIAL_FILE_SUFFIX}")
    )


def _ignore_unread(error: PathReadError) -> None:
    """Go on: the path is reported in another way."""


def unloaded_layer_paths(
    directory: Path, *, on_error: PathReadErrorHandler | None = None
) -> tuple[Path, ...]:
    """Paths in a layer directory that look like material data but would not be loaded.

    These are files whose suffix is ``.toml`` in another letter case (``STEEL.TOML``) and
    subdirectories that hold a ``.toml`` file at any depth. Skipping them silently would leave
    the public values in use while the foundry believes its own are, so they are errors
    (rule 11).

    Raises:
        mrfoundry.core.path_checks.PathReadError: if the directory or a directory below it
            cannot be listed, or an entry cannot be checked, so that such a file could be missed.
            With ``on_error`` the error goes there instead, and the rest is still searched.
            An entry with the suffix ``.toml`` in any letter case that cannot be checked is not
            reported as such: in lowercase, loading it reports the reason; otherwise it is
            returned here.
    """
    unloaded: list[Path] = []
    for path in list_directory(directory, on_error=on_error):
        found_anyway = path.suffix.lower() == MATERIAL_FILE_SUFFIX
        if is_directory(path, on_error=_ignore_unread if found_anyway else on_error):
            below = walk_directory(path, on_error=on_error)
            if any(item.suffix.lower() == MATERIAL_FILE_SUFFIX for item in below):
                unloaded.append(path)
        elif path.suffix.lower() == MATERIAL_FILE_SUFFIX and path.suffix != MATERIAL_FILE_SUFFIX:
            unloaded.append(path)
    return tuple(unloaded)


def _load_layer(directory: Path) -> dict[str, tuple[Material, Path]]:
    problem = directory_problem(directory, "materials")
    if problem is not None:
        raise MaterialLoadError(directory, problem)
    try:
        unloaded = unloaded_layer_paths(directory)
        files = material_files(directory)
    except PathReadError as error:
        raise MaterialLoadError(error.path, error.message) from error
    for path in unloaded:
        raise MaterialLoadError(path, UNLOADED_PATH_MESSAGE)
    found: dict[str, tuple[Material, Path]] = {}
    for path in files:
        material = load_material_file(path)
        # File names are unique in a directory, so this also makes ids unique within a layer.
        if path.name != material_file_name(material.id):
            raise MaterialLoadError(
                path,
                f"the file of material {material.id!r} must be named "
                f"{material_file_name(material.id)!r}",
            )
        found[material.id] = (material, path)
    return found


_IDENTITY_FIELDS: Final = ("kind", "family", "alloy_id", "mold_id")
"""Fields the user layer must repeat unchanged: they decide which checks and rules apply."""

_ADDABLE_FIELDS: Final[Mapping[str, str]] = {
    "binder": "a mold with another binder needs its own id",
    "thermal_model": (
        "leave thermal_model out to keep the public one; an alloy described by the other "
        "thermal model needs its own id"
    ),
}
"""Fields the user layer may leave out (the public value stays) or add, but never change.

A mold's tables depend on its binder and an alloy's thermal entries on its thermal model. So a
user layer may add thermal data to a public alloy that has none, but may not switch the model.
"""

_DESCRIPTIVE_FIELDS: Final = ("description", "designation", "standard")
"""Free-text fields the user layer may replace; a field it leaves out keeps the public value."""

_ENTHALPY_KEY: Final = ("enthalpy_j_per_kg",)

_FIXED_QUALIFIERS: Final[Mapping[str, frozenset[str]]] = {
    "density_solid_kg_per_m3": frozenset({"at_temperature_k"}),
    "density_liquid_kg_per_m3": frozenset({"at_temperature_k"}),
    "solidification_shrinkage": frozenset({"definition"}),
}
"""Qualifiers an override must repeat unchanged (issue #720).

They state how a value was measured or defined, not which value it is: a user value at another
``at_temperature_k`` or with another shrinkage ``definition`` would leave the public value in use
for every rule that asks for the public qualifier. Such an override is an error; the user layer
must use the public qualifier or a new material id. The other qualifiers (``element``,
``basis``, ``refers_to``, ``feeding_mode`` and the carbon equivalent ``definition``) identify an
entry, so a user entry with another value is a new entry, not an override.
"""

_MOLD_TABLE_FRACTIONS: Final = frozenset({"moisture_mass_fraction", "binder_mass_fraction"})
"""Mold properties the mold's tables depend on (ADR 0010 section 1); never changed by override.

A mold with another moisture or binder fraction is another material with its own id and its own
(or explicitly copied) tables (issue #720).
"""


def _override_key(entry: ScalarProperty | TableProperty) -> tuple[str, ...]:
    """The entry's key without the qualifiers an override must repeat unchanged."""
    fixed = _FIXED_QUALIFIERS.get(entry.prop, frozenset())
    qualifiers = sorted(set(PROPERTY_CATALOG[entry.prop].qualifiers) - fixed)
    return (entry.prop, *(f"{name}={getattr(entry, name)}" for name in qualifiers))


def _check_fixed_qualifiers(
    entry: ScalarProperty | TableProperty,
    public: tuple[Material, Path],
    user_path: Path,
) -> None:
    """Reject a user entry that overrides a public one with another fixed qualifier."""
    key = _override_key(entry)
    matches = [item for item in public[0].entries if _override_key(item) == key]
    if not matches:
        return
    # The full keys differ while the override keys match, so a fixed qualifier differs.
    names = sorted(_FIXED_QUALIFIERS[entry.prop])
    given = ", ".join(f"{name} = {_shown(getattr(entry, name))}" for name in names)
    public_values = "; ".join(
        sorted(
            {
                ", ".join(f"{name} = {_shown(getattr(item, name))}" for name in names)
                for item in matches
            }
        )
    )
    raise MaterialLoadError(
        user_path,
        f"{entry.prop} with {given} differs from the public layer ({public_values}, "
        f"{public[1]}); an override must use the same {' and '.join(names)}, or the material "
        "needs a new material id",
    )


def _check_mold_fraction(
    entry: ScalarProperty | TableProperty,
    overridden: ScalarProperty | TableProperty,
    public_path: Path,
    user_path: Path,
) -> None:
    """Reject a user value that changes a public moisture or binder fraction."""
    if entry.prop not in _MOLD_TABLE_FRACTIONS:
        return
    if not isinstance(entry, ScalarProperty) or not isinstance(overridden, ScalarProperty):
        return  # pragma: no cover - both are scalar-only properties
    if entry.value != overridden.value:
        raise MaterialLoadError(
            user_path,
            f"{entry.prop} = {entry.value!r} differs from the public layer "
            f"({overridden.value!r}, {public_path}); the mold's tables depend on it, so a mold "
            "with another moisture or binder fraction needs its own id, with its own (or "
            "explicitly copied) tables",
        )


def _merged_fields(
    public: tuple[Material, Path],
    user: tuple[Material, Path],
    entries: Mapping[tuple[str, ...], ResolvedEntry],
) -> dict[str, Any]:
    """Material-level fields of a material defined in both layers (rule 11: never silent)."""
    fields = public[0].model_dump(exclude={"properties", "tables"})

    def differs(name: str, note: str) -> MaterialLoadError:
        return MaterialLoadError(
            user[1],
            f"{name} = {_shown(getattr(user[0], name))} differs from the public layer "
            f"({_shown(getattr(public[0], name))}, {public[1]}); {note}",
        )

    for name in _IDENTITY_FIELDS:
        if getattr(public[0], name) != getattr(user[0], name):
            note = f"repeat it unchanged; a material with another {name} needs its own id"
            raise differs(name, note)
    for name in _DESCRIPTIVE_FIELDS:
        if getattr(user[0], name) is not None:
            fields[name] = getattr(user[0], name)
    for name, note in _ADDABLE_FIELDS.items():
        value = getattr(user[0], name)
        if value is not None:
            if getattr(public[0], name) not in (None, value):
                raise differs(name, note)
            fields[name] = value
    # The reference temperature belongs to the enthalpy table in use. The user layer may not
    # change it next to the public table, which would then be read against another reference.
    if user[0].reference_temperature_k is not None:
        enthalpy = entries.get(_ENTHALPY_KEY)
        public_table = enthalpy is not None and enthalpy.layer is Layer.PUBLIC
        if public_table and user[0].reference_temperature_k != public[0].reference_temperature_k:
            raise differs(
                "reference_temperature_k",
                "it may change only together with the enthalpy_j_per_kg table",
            )
        fields["reference_temperature_k"] = user[0].reference_temperature_k
    return fields


def _shown(value: object) -> str:
    """A field value for an error message: an enum by its TOML value, not its Python repr."""
    return repr(value.value) if isinstance(value, StrEnum) else repr(value)


def _merge(
    public: tuple[Material, Path] | None, user: tuple[Material, Path] | None
) -> ResolvedMaterial:
    entries: dict[tuple[str, ...], ResolvedEntry] = {}
    if public is not None:
        for entry in public[0].entries:
            entries[entry.key] = ResolvedEntry(entry, Layer.PUBLIC, public[1])
    if user is not None:
        for entry in user[0].entries:
            previous = entries.get(entry.key)
            overridden = previous.entry if previous is not None else None
            if public is not None and overridden is None:
                _check_fixed_qualifiers(entry, public, user[1])
            if public is not None and overridden is not None:
                _check_mold_fraction(entry, overridden, public[1], user[1])
            if overridden is not None and type(overridden) is not type(entry):
                form = "table" if isinstance(overridden, TableProperty) else "scalar"
                raise MaterialLoadError(
                    user[1],
                    f"{entry.prop} is a {form} in the public layer and must stay one in the "
                    "user layer",
                )
            entries[entry.key] = ResolvedEntry(entry, Layer.USER, user[1], overridden)
    base = user[0] if user is not None else public[0] if public is not None else None
    if base is None:  # pragma: no cover - callers pass at least one layer
        raise ValueError("no layer given")
    if public is not None and user is not None:
        resolved = [item.entry for item in entries.values()]
        merged = Material.model_validate(
            {
                **_merged_fields(public, user, entries),
                "properties": [e for e in resolved if isinstance(e, ScalarProperty)],
                "tables": [e for e in resolved if isinstance(e, TableProperty)],
            }
        )
        return ResolvedMaterial(merged, entries)
    return ResolvedMaterial(base, entries)


_PAIR_KINDS: Final = (("alloy_id", MaterialKind.ALLOY), ("mold_id", MaterialKind.MOLD))


def _check_pairs(resolved: Mapping[str, ResolvedMaterial]) -> Iterator[tuple[str, str]]:
    """Yield ``(material id, message)`` for every interface whose pair is not loaded."""
    for material_id, item in resolved.items():
        if item.material.kind is not MaterialKind.INTERFACE:
            continue
        for name, kind in _PAIR_KINDS:
            target_id = getattr(item.material, name)
            target = resolved.get(target_id)
            if target is None:
                yield material_id, f"{name} {target_id!r} is not a material in the loaded layers"
            elif target.material.kind is not kind:
                found = target.material.kind.value
                yield material_id, f"{name} {target_id!r} is of kind {found!r}, not {kind.value!r}"


def load_materials(public_dir: Path, user_dir: Path | None = None) -> MaterialRegistry:
    """Load the public layer and, if given, the user/foundry layer on top of it.

    The user layer may add materials and override public ones per property (matched by the
    property and its qualifiers). An override must repeat a density's ``at_temperature_k`` and
    the shrinkage ``definition`` of the public entry, and may not change a mold's
    ``moisture_mass_fraction`` or ``binder_mass_fraction``: those need a new material id. It may
    not change a material's kind, family or interface pair.
    It may leave out or add, but not change, an alloy's thermal model and a mold's binder, and
    the merged material must still pass every check (for example, a user enthalpy table cannot
    be added to a public ``cp_latent`` alloy). Its ``description``, ``designation`` and
    ``standard`` replace the public ones when given. Its ``reference_temperature_k`` may not
    differ from the public one while the public enthalpy table is in use.

    A file or subdirectory that looks like material data but would not load (``STEEL.TOML``,
    ``sub/steel.toml``) is an error, never skipped silently.

    Raises:
        MaterialLoadError: if a directory does not exist, is not a directory, cannot be listed
            (also a subdirectory) or holds such a file, a file fails to load, a file is not named
            after its material id, the layers are inconsistent, or an interface names an alloy or
            mold that is not loaded.
    """
    public = _load_layer(public_dir)
    user = _load_layer(user_dir) if user_dir is not None else {}

    def path_of(material_id: str) -> Path:
        return user[material_id][1] if material_id in user else public[material_id][1]

    resolved: dict[str, ResolvedMaterial] = {}
    for material_id in sorted(public.keys() | user.keys()):
        try:
            resolved[material_id] = _merge(public.get(material_id), user.get(material_id))
        except ValidationError as error:
            raise MaterialLoadError(
                path_of(material_id), _format_validation_error(error)
            ) from error
    for material_id, message in _check_pairs(resolved):
        raise MaterialLoadError(path_of(material_id), message)
    return MaterialRegistry(resolved)
