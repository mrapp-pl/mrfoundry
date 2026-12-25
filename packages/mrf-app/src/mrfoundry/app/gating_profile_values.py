"""The inputs of a gating calculation that a foundry profile can give (ADR 0016, ADR 0017).

Each function asks a :class:`~mrfoundry.core.profile.ProfileResolver` for one input of
:class:`~mrfoundry.workflow.GatingInputs` and returns :class:`ProfileCandidates`: what fits the
query, as the type the calculation takes, and what was left out, each with a reason. The module
has no Qt, no ``tr()`` and no state, and it calculates and converts nothing.

**Nothing is chosen for the engineer.** Every matching preset, pour time method and filter is a
candidate of its own. No value in any layer gives an empty result, not an error and not a
default. Of several entries of *one parameter or table id* the resolver takes the most specific
one, and a project override comes before the profile (:class:`ProfileResolver`); that order is
the resolver's, not this module's.

**Warnings and sources** are those of the resolver, unchanged, and the caller has to keep
the warnings: the calculation does not repeat them. An override or a public constant without a
source has no key; a profile entry has the key of the profile even while its source is
``TODO(source)``, which only the ``missing_source`` warning says. The resolver does not resolve
catalog records, so a filter gets the warnings of its own entry, and the draft warning, here.

**Where a value holds** is in :class:`ProfileCandidate`: ``valid_range``, ``input_domain`` and
``mass_range_kg``. The resolver checked them for the mass of the query, and the calculation does
not know them, so another mass needs a new query.

**The query is passed on as it is.** It holds one mass with one ``mass_basis`` and one
``pour_time_definition``, but the loss coefficient, a pour time coefficient and a chart may
belong to different ones. The resolver then refuses the value, and its message is in
:attr:`ProfileCandidates.left_out`. A caller that wants each value checked against the mass it
is used with makes one query per input.

What a profile does not state is not filled in:

* no field says that a velocity limit is verified, so it is given as not verified, which the
  calculation reports;
* the number of filters is the engineer's, so a filter gives :class:`FilterCriteria`, the rest
  of a :class:`~mrfoundry.workflow.FilterInput`;
* a pour time method ``manual``, or ``sqrt_mass`` without a coefficient that matches, holds no
  value, so it is neither a candidate nor left out.

The resolver does not list its overrides, public constants and the public presets that do not
match. A pour time coefficient there is found only under :data:`POUR_TIME_COEFFICIENT_ID` or an
id the profile uses for one, and a public preset that only lacks the mass is not reported.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Final

from mrfoundry.core.constants import Confidence, Constant
from mrfoundry.core.profile import (
    POUR_TIME_UNIT,
    SQRT_MASS_COEFFICIENT_UNIT,
    AppliesTo,
    FilterRecord,
    MassBasis,
    MassRange,
    Parameter,
    PourTimeMethodRecord,
    Preset,
    ProfileQuery,
    ProfileResolutionError,
    ProfileResolver,
    ProfileTable,
    ProjectOverride,
    ResolutionLayer,
    Resolved,
    pour_time_method_mismatches,
)
from mrfoundry.core.validity import (
    RuleWarning,
    ValidityRange,
    WarningCode,
    is_normal_positive,
)
from mrfoundry.rules.gating import GatingRatio
from mrfoundry.workflow import (
    ChartPourTime,
    GatingRatioInput,
    LossCoefficientInput,
    SourcedValue,
    SqrtMassPourTime,
    VelocityLimitInput,
)

__all__ = [
    "LOSS_COEFFICIENT_ID",
    "POUR_TIME_COEFFICIENT_ID",
    "FilterCriteria",
    "LeftOut",
    "LeftOutReason",
    "ProfileCandidate",
    "ProfileCandidates",
    "filter_candidates",
    "gating_ratio_candidates",
    "loss_coefficient_candidates",
    "pour_time_candidates",
    "velocity_limit_candidates",
]

LOSS_COEFFICIENT_ID: Final = "loss_coefficient"
"""Parameter id of the loss coefficient ``mu`` (docs/foundry-profile.md)."""

POUR_TIME_COEFFICIENT_ID: Final = "pour_time_coefficient_s_per_kg0_5"
"""Parameter id of the pour time coefficient ``s``, as the example profiles write it. The format
does not fix it, so :func:`pour_time_candidates` also takes every other parameter of the profile
in ``s/kg^0.5``, the unit that only ``s`` has."""

_MASS_INPUT: Final = "mass_kg"
_VELOCITY_UNIT: Final = "m/s"


class LeftOutReason(StrEnum):
    """Why an entry is not a candidate; :attr:`LeftOut.message` has the details."""

    NOT_RESOLVED = "not_resolved"
    """The resolver refused: ambiguous entries, another unit, mass basis or pour time
    definition, or a query that is not valid."""
    MISSING_MASS = "missing_mass"
    """The entry holds for a mass range and the query gives no mass."""
    NOT_AN_INPUT = "not_an_input"
    """The entry cannot be written as an input of the calculation."""


@dataclass(frozen=True, kw_only=True)
class LeftOut:
    """An entry that could not become a candidate.

    Attributes:
        entry_id: The entry, or the parameter or table id when the resolver refused it as a
            whole; ``None`` when the query itself is not valid.
        reason: The kind of problem.
        message: What is wrong, in English; the resolver's own text for ``NOT_RESOLVED``.
        mass_range_kg: For ``MISSING_MASS``, the masses the entry applies to, the upper bound
            excluded; else ``None``.
        mass_basis: For ``MISSING_MASS``, the mass that ``mass_range_kg`` refers to; ``None`` when
            the profile does not state it, and for the other reasons.
    """

    entry_id: str | None
    reason: LeftOutReason
    message: str
    mass_range_kg: MassRange | None = None
    mass_basis: MassBasis | None = None


@dataclass(frozen=True, kw_only=True)
class ProfileCandidate[T]:
    """One value that the engineer can take over.

    Attributes:
        id: Stable id: the layer, the profile and the entry, without the profile revision. Two
            profiles never share one.
        description: The entry's own description (the reason of a project override).
        value: The input, ready for the calculation.
        source_keys: The source keys, as in ``value``.
        warnings: Every warning that comes with the value.
        layer: Project override, profile or public layer.
        confidence: The confidence the entry states.
        valid_range: The range stated for the value itself; for a chart, its masses. ``None``
            when the entry states none.
        input_domain: The query inputs the value holds for, by name.
        mass_range_kg: The masses the entry applies to, the upper bound excluded.
        mass_basis: The mass that the value, ``mass_range_kg`` or ``input_domain`` refers to.
        pour_time_definition: The pour time method record the value belongs to.
    """

    id: str
    description: str
    value: T
    source_keys: tuple[str, ...]
    warnings: tuple[RuleWarning, ...]
    layer: ResolutionLayer
    confidence: Confidence
    valid_range: ValidityRange | None = None
    input_domain: Mapping[str, ValidityRange] = field(default_factory=dict)
    mass_range_kg: MassRange | None = None
    mass_basis: MassBasis | None = None
    pour_time_definition: str | None = None


@dataclass(frozen=True, kw_only=True)
class ProfileCandidates[T]:
    """The candidates of one input, in the order of the profile, and what was left out."""

    candidates: tuple[ProfileCandidate[T], ...] = ()
    left_out: tuple[LeftOut, ...] = ()


@dataclass(frozen=True, kw_only=True)
class FilterCriteria:
    """A :class:`~mrfoundry.workflow.FilterInput` without the number of filters.

    Attributes:
        capacity_kg_per_m2: As in ``FilterInput``.
        filter_to_choke_ratio: As in ``FilterInput``. At least one of the two is given.
    """

    capacity_kg_per_m2: SourcedValue | None
    filter_to_choke_ratio: SourcedValue | None


def loss_coefficient_candidates(
    resolver: ProfileResolver, query: ProfileQuery
) -> ProfileCandidates[LossCoefficientInput]:
    """Find the loss coefficient ``mu``, with its validity range and effective-head method."""
    invalid = _invalid_query(resolver, query)
    if invalid is not None:
        return ProfileCandidates(left_out=(invalid,))
    resolved, left_out = _parameter(resolver, query, LOSS_COEFFICIENT_ID, unit="1")
    if resolved is None:
        return ProfileCandidates(left_out=left_out)
    mu = resolved.result.value
    if not is_normal_positive(mu) or mu > 1.0:
        problem = _not_an_input(_entry_id(resolved), f"loss coefficient {mu} is outside (0, 1]")
        return ProfileCandidates(left_out=(*left_out, problem))
    entry = resolved.entry
    value = LossCoefficientInput(
        value=mu,
        source_keys=resolved.result.source_keys,
        valid_range=_valid_range(resolved),
        effective_head_method=(
            entry.effective_head_method if isinstance(entry, Parameter | ProjectOverride) else None
        ),
    )
    return ProfileCandidates(
        candidates=(_parameter_candidate(resolver, resolved, value),), left_out=left_out
    )


def pour_time_candidates(
    resolver: ProfileResolver, query: ProfileQuery
) -> ProfileCandidates[SqrtMassPourTime | ChartPourTime]:
    """Find the pour time coefficients and the mass-time charts, the coefficients first.

    A chart is one candidate per pour time method record that names it, because the record
    states its mass basis. A ``handbook_*`` method is left out: the calculation has no such
    input.
    """
    invalid = _invalid_query(resolver, query)
    if invalid is not None:
        return ProfileCandidates(left_out=(invalid,))
    candidates: list[ProfileCandidate[SqrtMassPourTime | ChartPourTime]] = []
    left_out: list[LeftOut] = []
    for parameter_id in _coefficient_ids(resolver):
        resolved, problems = _parameter(
            resolver, query, parameter_id, unit=SQRT_MASS_COEFFICIENT_UNIT
        )
        left_out.extend(problems)
        if resolved is None:
            continue
        found = _sqrt_mass(resolver, resolved)
        if isinstance(found, LeftOut):
            left_out.append(found)
        else:
            candidates.append(_parameter_candidate(resolver, resolved, found))
    methods = [
        record
        for record in resolver.records("pour_time_method")
        if isinstance(record, PourTimeMethodRecord)
    ]
    for method in methods:
        if method.method == "chart":
            tables = [table for table in _tables(resolver) if table.id == method.table]
            left_out.extend(_missing_mass(resolver, query, tables, basis=method.mass_basis))
            chart = _chart(resolver, query, method, tables)
            if isinstance(chart, LeftOut):
                left_out.append(chart)
            elif chart is not None:
                candidates.append(chart)
        elif method.method not in ("sqrt_mass", "manual"):
            left_out.append(
                _not_an_input(
                    method.id, f"the calculation has no pour time method {method.method!r}"
                )
            )
    left_out.extend(_unusable_tables(resolver, query, {method.table for method in methods}))
    # Methods that share a chart find the same chart without a mass; it is named once.
    return ProfileCandidates(candidates=tuple(candidates), left_out=tuple(dict.fromkeys(left_out)))


def gating_ratio_candidates(
    resolver: ProfileResolver, query: ProfileQuery
) -> ProfileCandidates[GatingRatioInput]:
    """Find every gating ratio preset that applies to the query."""
    invalid = _invalid_query(resolver, query)
    if invalid is not None:
        return ProfileCandidates(left_out=(invalid,))
    own = resolver.profile.presets if resolver.profile is not None else ()
    # The resolver does not list a preset for another mass basis, but resolving it says why.
    any_basis = query.model_copy(update={"mass_basis": None})
    candidates: list[ProfileCandidate[GatingRatioInput]] = []
    left_out: list[LeftOut] = []
    for preset in resolver.presets(any_basis):
        try:
            resolved = resolver.preset(preset.id, query)
        except ProfileResolutionError as error:
            left_out.append(_not_resolved(preset.id, error))
            continue
        assert resolved is not None  # the resolver listed it
        ratio = resolved.result.value
        if not all(is_normal_positive(part) for part in ratio):
            left_out.append(_not_an_input(preset.id, f"ratio {list(ratio)} is too small a number"))
            continue
        candidates.append(
            _candidate(
                resolver,
                resolved,
                GatingRatioInput(
                    ratio=GatingRatio(*ratio),
                    system_type=preset.system_type,
                    source_keys=resolved.result.source_keys,
                ),
                description=preset.description,
                mass_range_kg=preset.applies_to.mass_range_kg,
                mass_basis=preset.mass_basis,
            )
        )
    left_out.extend(
        _missing_mass(resolver, query, (p for p in own if query.system in (None, p.system_type)))
    )
    return ProfileCandidates(candidates=tuple(candidates), left_out=tuple(left_out))


def velocity_limit_candidates(
    resolver: ProfileResolver, query: ProfileQuery, *, parameter_id: str
) -> ProfileCandidates[VelocityLimitInput]:
    """Find the ingate velocity limit, always as not verified (module docstring).

    Args:
        resolver: The layers to search.
        query: What the limit is needed for.
        parameter_id: The parameter id of the limit. The profile format does not fix one, and a
            parameter in ``m/s`` need not be this limit, so the caller names it.
    """
    invalid = _invalid_query(resolver, query)
    if invalid is not None:
        return ProfileCandidates(left_out=(invalid,))
    resolved, left_out = _parameter(resolver, query, parameter_id, unit=_VELOCITY_UNIT)
    if resolved is None:
        return ProfileCandidates(left_out=left_out)
    limit = resolved.result.value
    if not is_normal_positive(limit):
        problem = _not_an_input(_entry_id(resolved), f"velocity limit {limit} m/s is not positive")
        return ProfileCandidates(left_out=(*left_out, problem))
    value = VelocityLimitInput(
        velocity_limit_m_per_s=SourcedValue(limit, resolved.result.source_keys), verified=False
    )
    return ProfileCandidates(
        candidates=(_parameter_candidate(resolver, resolved, value),), left_out=left_out
    )


def filter_candidates(
    resolver: ProfileResolver, query: ProfileQuery
) -> ProfileCandidates[FilterCriteria]:
    """Find the filters of the profile's catalogs that state a capacity or an area ratio.

    A catalog record has no ``applies_to``, so every filter is a candidate. For a query that
    states ``filter = "none"`` they are all left out.
    """
    invalid = _invalid_query(resolver, query)
    if invalid is not None:
        return ProfileCandidates(left_out=(invalid,))
    profile = resolver.profile
    if profile is None:
        return ProfileCandidates()
    candidates: list[ProfileCandidate[FilterCriteria]] = []
    left_out: list[LeftOut] = []
    for record in resolver.records("filter"):
        assert isinstance(record, FilterRecord)
        capacity, ratio = record.capacity_kg_per_m2, record.min_area_ratio_to_choke
        given = [number for number in (capacity, ratio) if number is not None]
        problem = None
        if query.filter == "none":
            problem = "the query states that no filter is used"
        elif not given:
            problem = "the filter states neither capacity_kg_per_m2 nor min_area_ratio_to_choke"
        elif not all(is_normal_positive(number) for number in given):
            problem = "capacity_kg_per_m2 or min_area_ratio_to_choke is too small a number"
        if problem is not None:
            left_out.append(_not_an_input(record.id, problem))
            continue
        keys = (profile.source_key(record.entry_key), *record.source_keys)
        warnings = record.provenance_warnings(record.id)
        if profile.is_draft:
            warnings += (_draft_warning(profile.id, profile.revision, record.id),)
        candidates.append(
            ProfileCandidate(
                id=_profile_id(profile.id, record.id),
                description=(
                    f"{record.manufacturer}, {record.product}, {record.grade}: {record.description}"
                ),
                value=FilterCriteria(
                    capacity_kg_per_m2=None if capacity is None else SourcedValue(capacity, keys),
                    filter_to_choke_ratio=None if ratio is None else SourcedValue(ratio, keys),
                ),
                source_keys=keys,
                warnings=warnings,
                layer=ResolutionLayer.PROFILE,
                confidence=record.confidence,
            )
        )
    return ProfileCandidates(candidates=tuple(candidates), left_out=tuple(left_out))


# ---------------------------------------------------------------------------
# Resolution
# ---------------------------------------------------------------------------


def _invalid_query(resolver: ProfileResolver, query: ProfileQuery) -> LeftOut | None:
    """The resolver's message when it refuses the query whatever is asked for."""
    try:
        resolver.expand(query)
    except ProfileResolutionError as error:
        return _not_resolved(None, error)
    return None


def _parameter(
    resolver: ProfileResolver, query: ProfileQuery, parameter_id: str, *, unit: str
) -> tuple[Resolved[float] | None, tuple[LeftOut, ...]]:
    own = resolver.profile.parameters if resolver.profile is not None else ()
    left_out = _missing_mass(resolver, query, (e for e in own if e.id == parameter_id))
    try:
        return resolver.parameter(parameter_id, query, unit=unit), left_out
    except ProfileResolutionError as error:
        return None, (_not_resolved(parameter_id, error), *left_out)


def _missing_mass(
    resolver: ProfileResolver,
    query: ProfileQuery,
    entries: Iterable[Parameter | Preset | ProfileTable],
    *,
    basis: MassBasis | None = None,
) -> tuple[LeftOut, ...]:
    """The entries that only the missing mass of the query keeps from matching.

    ``basis`` is the mass of an entry that states none itself: that of the method of a chart.
    """
    if _MASS_INPUT in query.inputs:
        return ()
    return tuple(
        LeftOut(
            entry_id=entry.entry_key,
            reason=LeftOutReason.MISSING_MASS,
            message=(
                f"{entry.entry_key} applies to a mass range ({entry.applies_to.describe()}), but "
                f"the query gives no {_MASS_INPUT}"
            ),
            mass_range_kg=entry.applies_to.mass_range_kg,
            mass_basis=_stated_basis(entry) or basis,
        )
        for entry in entries
        if entry.applies_to.mass_range_kg is not None
        and _matches_but_for_mass(resolver, query, entry.applies_to)
    )


def _stated_basis(entry: Parameter | Preset | ProfileTable) -> MassBasis | None:
    return entry.checked_mass_basis if isinstance(entry, Parameter) else entry.mass_basis


def _matches_but_for_mass(
    resolver: ProfileResolver, query: ProfileQuery, applies_to: AppliesTo
) -> bool:
    return resolver.matches(applies_to.model_copy(update={"mass_range_kg": None}), query)


def _coefficient_ids(resolver: ProfileResolver) -> tuple[str, ...]:
    """The ids that may hold ``s``: the usual one, then the profile's others in its unit."""
    own = resolver.profile.parameters if resolver.profile is not None else ()
    others = (entry.id for entry in own if entry.unit == SQRT_MASS_COEFFICIENT_UNIT)
    return tuple(dict.fromkeys((POUR_TIME_COEFFICIENT_ID, *others)))


def _sqrt_mass(resolver: ProfileResolver, resolved: Resolved[float]) -> SqrtMassPourTime | LeftOut:
    entry, coefficient = resolved.entry, resolved.result.value
    if not is_normal_positive(coefficient):
        return _not_an_input(
            _entry_id(resolved), f"pour time coefficient {coefficient} s/kg^0.5 is not positive"
        )
    basis = entry.mass_basis if isinstance(entry, Parameter | ProjectOverride) else None
    if basis is None:
        return _not_an_input(
            _entry_id(resolved),
            "the pour time coefficient states no mass basis (casting or gross_poured)",
        )
    # The resolver checks this for an override; a profile loads without the check.
    if isinstance(entry, Parameter) and entry.pour_time_definition is not None:
        method = resolver.record(entry.pour_time_definition)
        if not isinstance(method, PourTimeMethodRecord):
            return _not_an_input(
                entry.entry_key,
                f"pour_time_definition {entry.pour_time_definition!r} is not a pour time method "
                "record of the profile",
            )
        mismatches = pour_time_method_mismatches(entry.unit, basis, method)
        if mismatches:
            return _not_an_input(entry.entry_key, "; ".join(mismatches))
    return SqrtMassPourTime(
        coefficient_s_per_sqrt_kg=SourcedValue(coefficient, resolved.result.source_keys),
        mass_basis=basis,
    )


def _tables(resolver: ProfileResolver) -> tuple[ProfileTable, ...]:
    return resolver.profile.tables if resolver.profile is not None else ()


def _chart(
    resolver: ProfileResolver,
    query: ProfileQuery,
    method: PourTimeMethodRecord,
    tables: list[ProfileTable],
) -> ProfileCandidate[SqrtMassPourTime | ChartPourTime] | LeftOut | None:
    """The chart of a method record, why it is left out, or ``None`` when none applies."""
    profile, table_id, basis = resolver.profile, method.table, method.mass_basis
    assert profile is not None  # it holds the record
    assert table_id is not None  # a chart method has both, the record's model checks it
    assert basis is not None
    if not tables:
        return _not_an_input(method.id, f"the profile has no table {table_id!r}")
    try:
        resolved = resolver.table_value(table_id, query, unit=POUR_TIME_UNIT)
    except ProfileResolutionError as error:
        return _not_resolved(method.id, error)
    if resolved is None:
        return None
    # The resolver accepts the definition of any method that names the table, and checks no
    # basis when they differ. The candidate is for this method alone.
    for name, stated, given in (
        ("pour_time_definition", method.id, query.pour_time_definition),
        ("mass_basis", basis, query.mass_basis),
    ):
        if given not in (None, stated):
            return LeftOut(
                entry_id=method.id,
                reason=LeftOutReason.NOT_RESOLVED,
                message=(
                    f"{table_id} ({method.id}) is valid only with {name} {stated!r}, but the "
                    f"query has {given!r}"
                ),
            )
    entry = resolved.entry
    assert isinstance(entry, ProfileTable)
    if entry.x_quantity != _MASS_INPUT:
        return _not_an_input(
            method.id, f"table {entry.entry_key} is over {entry.x_quantity}, not over {_MASS_INPUT}"
        )
    if entry.mass_basis not in (None, basis):
        return _not_an_input(
            method.id,
            f"table {entry.entry_key} states mass_basis {entry.mass_basis!r}, but the method "
            f"{basis!r}",
        )
    if not all(is_normal_positive(time) for time in entry.y):
        return _not_an_input(
            method.id, f"chart {entry.entry_key} has a pour time that is not positive"
        )
    chart = entry.table()
    # A point at 0 kg is allowed: a chart may start at the origin of the mass axis.
    if chart.x_min < 0.0:
        return _not_an_input(
            method.id, f"chart {entry.entry_key} has a negative mass, {chart.x_min} kg"
        )
    keys = resolved.result.source_keys
    return ProfileCandidate(
        id=_profile_id(profile.id, f"{method.id}/{entry.entry_key}"),
        description=f"{method.description} / {entry.description}",
        value=ChartPourTime(chart=chart, mass_basis=basis, source_keys=keys),
        source_keys=keys,
        warnings=resolved.result.warnings,
        layer=resolved.layer,
        confidence=resolved.confidence,
        valid_range=chart.domain,
        mass_range_kg=entry.applies_to.mass_range_kg,
        mass_basis=basis,
        pour_time_definition=method.id,
    )


def _unusable_tables(
    resolver: ProfileResolver, query: ProfileQuery, named: set[str | None]
) -> tuple[LeftOut, ...]:
    """The pour times over mass that match the query, but that no method record names."""
    return tuple(
        _not_an_input(
            table.entry_key,
            f"no pour time method names table {table.id!r}, so its mass basis is not known",
        )
        for table in _tables(resolver)
        if table.id not in named
        and (table.x_quantity, table.y_unit) == (_MASS_INPUT, POUR_TIME_UNIT)
        and (
            resolver.matches(table.applies_to, query)
            if _MASS_INPUT in query.inputs
            else _matches_but_for_mass(resolver, query, table.applies_to)
        )
    )


# ---------------------------------------------------------------------------
# Candidates
# ---------------------------------------------------------------------------


def _profile_id(profile_id: str, entry_id: str) -> str:
    return f"{ResolutionLayer.PROFILE.value}:{profile_id}#{entry_id}"


def _entry_id(resolved: Resolved[float]) -> str:
    entry = resolved.entry
    return entry.entry_key if isinstance(entry, Parameter) else resolved.id


def _valid_range(resolved: Resolved[float]) -> ValidityRange | None:
    entry = resolved.entry
    return entry.valid_range if isinstance(entry, Parameter | Constant) else None


def _candidate[V, T](
    resolver: ProfileResolver,
    resolved: Resolved[V],
    value: T,
    *,
    description: str,
    entry_id: str | None = None,
    valid_range: ValidityRange | None = None,
    input_domain: Mapping[str, ValidityRange] | None = None,
    mass_range_kg: MassRange | None = None,
    mass_basis: MassBasis | None = None,
    pour_time_definition: str | None = None,
) -> ProfileCandidate[T]:
    name = resolved.id if entry_id is None else entry_id
    if resolved.layer is ResolutionLayer.PROFILE:
        assert resolver.profile is not None  # the layer exists only with a profile
        candidate_id = _profile_id(resolver.profile.id, name)
    else:
        candidate_id = f"{resolved.layer.value}:{name}"
    return ProfileCandidate(
        id=candidate_id,
        description=description,
        value=value,
        source_keys=resolved.result.source_keys,
        warnings=resolved.result.warnings,
        layer=resolved.layer,
        confidence=resolved.confidence,
        valid_range=valid_range,
        input_domain=dict(input_domain or {}),
        mass_range_kg=mass_range_kg,
        mass_basis=mass_basis,
        pour_time_definition=pour_time_definition,
    )


def _parameter_candidate[T](
    resolver: ProfileResolver, resolved: Resolved[float], value: T
) -> ProfileCandidate[T]:
    entry = resolved.entry
    if isinstance(entry, Parameter):
        return _candidate(
            resolver,
            resolved,
            value,
            description=entry.description,
            entry_id=entry.entry_key,
            valid_range=entry.valid_range,
            input_domain=entry.input_domain,
            mass_range_kg=entry.applies_to.mass_range_kg,
            mass_basis=entry.checked_mass_basis,
            pour_time_definition=entry.pour_time_definition,
        )
    if isinstance(entry, ProjectOverride):
        return _candidate(
            resolver,
            resolved,
            value,
            description=entry.reason,
            mass_basis=entry.mass_basis,
            pour_time_definition=entry.pour_time_definition,
        )
    assert isinstance(entry, Constant)  # a parameter has no other kind of entry
    return _candidate(
        resolver,
        resolved,
        value,
        description=entry.description,
        valid_range=entry.valid_range,
    )


def _draft_warning(profile_id: str, revision: int, quantity: str) -> RuleWarning:
    """The warning the resolver adds to a value of a draft; it does not resolve records."""
    return RuleWarning(
        code=WarningCode.LOW_CONFIDENCE,
        quantity=quantity,
        message=(
            f"foundry profile {profile_id!r} r{revision} is a draft: its values are not reviewed "
            "and released"
        ),
    )


def _not_resolved(entry_id: str | None, error: ProfileResolutionError) -> LeftOut:
    return LeftOut(entry_id=entry_id, reason=LeftOutReason.NOT_RESOLVED, message=str(error))


def _not_an_input(entry_id: str, message: str) -> LeftOut:
    return LeftOut(entry_id=entry_id, reason=LeftOutReason.NOT_AN_INPUT, message=message)
