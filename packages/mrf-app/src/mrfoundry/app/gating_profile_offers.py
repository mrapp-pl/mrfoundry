"""What a foundry profile offers for the inputs that stand in the gating input panel.

:mod:`mrfoundry.app.gating_profile_values` answers one query for one input. This module makes the
queries from what is known of the calculation (:class:`KnownInputs`) and joins the answers into one
:class:`Offer` per input. It has no Qt and no texts of its own, and it chooses nothing.

Which mass belongs to which input
---------------------------------

A query has one mass and one mass basis:

* The loss coefficient belongs to the gross poured mass, and to the effective head from the real
  shape of the casting, which is the head of the calculation.
* A pour time coefficient, a chart, a ratio preset and a velocity limit each state their own basis.
  So they are looked up twice, with the casting mass and with the gross poured mass, and each answer
  is kept only for the basis that the value states. The calculation takes the same mass for it. A
  value that states no basis gets the warnings of both masses.

A value that the profile states for one of its mold types is offered only while that mold type is
chosen (:attr:`KnownInputs.mold_type`). :attr:`Offer.for_mold_type` names those of the others. The
mold type only selects values: the calculation knows no more than the kind of mold.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Iterable
from dataclasses import dataclass, replace
from typing import Final, get_args

from mrfoundry.app.gating_profile_values import (
    LOSS_COEFFICIENT_ID,
    POUR_TIME_COEFFICIENT_ID,
    FilterCriteria,
    LeftOut,
    LeftOutReason,
    ProfileCandidate,
    ProfileCandidates,
    filter_candidates,
    gating_ratio_candidates,
    loss_coefficient_candidates,
    pour_time_candidates,
    velocity_limit_candidates,
)
from mrfoundry.core.profile import (
    POUR_TIME_UNIT,
    SQRT_MASS_COEFFICIENT_UNIT,
    EffectiveHeadMethod,
    FilterUse,
    MassBasis,
    MoldClass,
    MoldRecord,
    Parameter,
    Preset,
    Profile,
    ProfileQuery,
    ProfileResolutionError,
    ProfileResolver,
    ProfileTable,
    SystemType,
)
from mrfoundry.core.validity import is_normal_positive
from mrfoundry.workflow import (
    ChartPourTime,
    GatingRatioInput,
    LossCoefficientInput,
    SqrtMassPourTime,
    VelocityLimitInput,
)

__all__ = [
    "GatingOffers",
    "KnownInputs",
    "Offer",
    "OfferedValue",
    "gating_offers",
    "known_masses_kg",
    "mold_types",
]

OfferedValue = (
    LossCoefficientInput
    | SqrtMassPourTime
    | ChartPourTime
    | GatingRatioInput
    | VelocityLimitInput
    | FilterCriteria
)
"""An input that a profile can give."""

_VELOCITY_UNIT: Final = "m/s"
_HEAD_METHOD: Final[EffectiveHeadMethod] = "fill_profile"
"""The effective head that :func:`mrfoundry.workflow.calculate_gating` sizes the choke with."""


@dataclass(frozen=True, kw_only=True)
class KnownInputs:
    """What is known of the calculation that the values are for; ``None`` is not known.

    Attributes:
        alloy_id: The alloy of the project.
        mold: The kind of mold.
        mold_type: The mold type of the profile that the engineer chose, one of :func:`mold_types`.
        system: The system type.
        filter: Whether the gating system has a filter.
        casting_mass_kg: Mass of the casting.
        gross_poured_mass_kg: Mass of the casting, the risers and the gating system.
    """

    alloy_id: str | None = None
    mold: MoldClass | None = None
    mold_type: str | None = None
    system: SystemType | None = None
    filter: FilterUse | None = None
    casting_mass_kg: float | None = None
    gross_poured_mass_kg: float | None = None


@dataclass(frozen=True, kw_only=True)
class Offer[T: OfferedValue](ProfileCandidates[T]):
    """The candidates of one input and what was left out.

    Attributes:
        for_mold_type: The entries that would fit too, but hold for a mold type of the foundry that
            is not chosen.
    """

    for_mold_type: tuple[str, ...] = ()


@dataclass(frozen=True, kw_only=True)
class GatingOffers:
    """What the profile offers for each input.

    Attributes:
        problem: Why the profile cannot be asked at all, in English and for a developer, or an
            empty text. Then every offer is empty.
    """

    problem: str = ""
    loss_coefficient: Offer[LossCoefficientInput] = Offer()
    pour_time: Offer[SqrtMassPourTime | ChartPourTime] = Offer()
    gating_ratio: Offer[GatingRatioInput] = Offer()
    velocity_limit: Offer[VelocityLimitInput] = Offer()
    filters: Offer[FilterCriteria] = Offer()


def known_masses_kg(
    *,
    casting_volume_m3: float | None,
    density_solid_kg_per_m3: float | None,
    riser_volumes_m3: Iterable[float | None],
    gating_mass_kg: float | None,
) -> tuple[float | None, float | None]:
    """The casting mass and the gross poured mass, each ``None`` while a part of it is not known.

    They only select profile values. They are those of
    :func:`mrfoundry.analysis.gating_inputs.mass_balance`, which the calculation uses, but that
    function checks the whole surface mesh, too slow for every key press.
    """
    if casting_volume_m3 is None or density_solid_kg_per_m3 is None:
        return None, None
    casting = density_solid_kg_per_m3 * casting_volume_m3
    if not is_normal_positive(casting):
        return None, None
    volumes = tuple(riser_volumes_m3)
    risers = tuple(density_solid_kg_per_m3 * volume for volume in volumes if volume is not None)
    if gating_mass_kg is None or len(risers) < len(volumes):
        return casting, None
    parts = (casting, *risers, gating_mass_kg)
    if not all(0.0 <= part < math.inf for part in parts):
        return casting, None
    try:
        return casting, math.fsum(parts)
    except OverflowError:
        return casting, None


def mold_types(profile: Profile, mold: MoldClass | None) -> tuple[MoldRecord, ...]:
    """The mold types of ``profile`` that are of the kind ``mold``; all while it is not known."""
    return tuple(
        record
        for record in profile.records
        if isinstance(record, MoldRecord) and mold in (None, record.mold_class)
    )


def gating_offers(profile: Profile, known: KnownInputs) -> GatingOffers:
    """Look up every input of the calculation that ``profile`` can give."""
    resolver = ProfileResolver(profile)
    try:
        loss_query = _query(
            known, "gross_poured", mass_basis="gross_poured", effective_head_method=_HEAD_METHOD
        )
        resolver.expand(loss_query)
    except ProfileResolutionError as error:
        return GatingOffers(problem=str(error))
    except ValueError:  # an alloy id that no profile can hold
        return GatingOffers(problem=f"alloy {known.alloy_id!r} is not a valid alloy id")

    parameters = profile.parameters
    velocity_ids = tuple(
        dict.fromkeys(entry.id for entry in parameters if entry.unit == _VELOCITY_UNIT)
    )
    loss = loss_coefficient_candidates(resolver, loss_query)
    pour_time = _for_each_basis(resolver, known, pour_time_candidates)
    ratio = _joined(
        # The engineer chooses the system type with the ratio, so every type is offered.
        _for_each_basis(resolver, known, gating_ratio_candidates, system=system)
        for system in get_args(SystemType)
    )
    velocity = _joined(_velocity_limits(resolver, known, name) for name in velocity_ids)
    # The engineer adds a filter by picking one, so none is left out while there is none.
    filters = filter_candidates(resolver, _query(known, "gross_poured", filter=None))

    def for_mold_type(entries: Iterable[Parameter | Preset | ProfileTable]) -> tuple[str, ...]:
        return _for_mold_type(resolver, known, entries)

    return GatingOffers(
        loss_coefficient=_offer(
            loss, for_mold_type(entry for entry in parameters if entry.id == LOSS_COEFFICIENT_ID)
        ),
        pour_time=_offer(
            pour_time,
            for_mold_type(
                (
                    *(
                        entry
                        for entry in parameters
                        if entry.id == POUR_TIME_COEFFICIENT_ID
                        or entry.unit == SQRT_MASS_COEFFICIENT_UNIT
                    ),
                    *(table for table in profile.tables if table.y_unit == POUR_TIME_UNIT),
                )
            ),
        ),
        gating_ratio=_offer(ratio, for_mold_type(profile.presets)),
        velocity_limit=_offer(
            velocity, for_mold_type(entry for entry in parameters if entry.id in velocity_ids)
        ),
        filters=_offer(filters, ()),
    )


def _offer[T: OfferedValue](
    found: ProfileCandidates[T], for_mold_type: tuple[str, ...]
) -> Offer[T]:
    """The offer of one input.

    An entry that does not state its mass is offered when it holds for one of the two, and then it
    is not also left out because the other one is missing.
    """
    offered = {candidate.id.rpartition("#")[2] for candidate in found.candidates}
    left_out = tuple(
        item
        for item in found.left_out
        if item.reason is not LeftOutReason.MISSING_MASS
        or item.mass_basis is not None
        or item.entry_id not in offered
    )
    return Offer(candidates=found.candidates, left_out=left_out, for_mold_type=for_mold_type)


def _query(known: KnownInputs, mass: MassBasis, **changes: object) -> ProfileQuery:
    """The query with the mass ``mass``; ``changes`` replace or add what else it states."""
    mass_kg = known.casting_mass_kg if mass == "casting" else known.gross_poured_mass_kg
    values: dict[str, object] = {
        "alloy_id": known.alloy_id,
        "mold": known.mold,
        "mold_type": known.mold_type,
        "system": known.system,
        "filter": known.filter,
        "inputs": {} if mass_kg is None else {"mass_kg": mass_kg},
    }
    return ProfileQuery.model_validate(values | changes)


def _for_each_basis[T](
    resolver: ProfileResolver,
    known: KnownInputs,
    find: Callable[[ProfileResolver, ProfileQuery], ProfileCandidates[T]],
    **changes: object,
) -> ProfileCandidates[T]:
    """Ask once per mass, and keep what holds for that mass.

    A value of the other basis is refused by the resolver, which is no reason to report: the other
    query finds it. So what was left out is taken from a query that states no basis.
    """
    found: list[ProfileCandidates[T]] = []
    for basis in get_args(MassBasis):
        stated = find(resolver, _query(known, basis, mass_basis=basis, **changes))
        left_out = find(resolver, _query(known, basis, **changes)).left_out
        found.append(
            ProfileCandidates(
                candidates=stated.candidates,
                left_out=tuple(item for item in left_out if not _is_for_other_mass(item, basis)),
            )
        )
    return _joined(found)


def _is_for_other_mass(item: LeftOut, basis: MassBasis) -> bool:
    """Whether an entry only misses this mass, but holds for the other one."""
    return item.reason is LeftOutReason.MISSING_MASS and item.mass_basis not in (None, basis)


def _velocity_limits(
    resolver: ProfileResolver, known: KnownInputs, parameter_id: str
) -> ProfileCandidates[VelocityLimitInput]:
    found = _for_each_basis(
        resolver,
        known,
        lambda asked, query: velocity_limit_candidates(asked, query, parameter_id=parameter_id),
    )
    # A value that holds for the mass is more specific than one of the same id for any mass.
    for_mass = tuple(c for c in found.candidates if c.mass_basis is not None)
    # The entry may have an id of its own, and the id of the parameter helps to tell what it is.
    named = tuple(
        replace(c, description=f"{parameter_id}: {c.description}")
        for c in for_mass or found.candidates
    )
    return ProfileCandidates(candidates=named, left_out=found.left_out)


def _joined[T](parts: Iterable[ProfileCandidates[T]]) -> ProfileCandidates[T]:
    """All candidates and what was left out, each one once."""
    candidates: dict[str, ProfileCandidate[T]] = {}
    left_out: dict[LeftOut, None] = {}
    for part in parts:
        for candidate in part.candidates:
            known = candidates.get(candidate.id, candidate)
            warnings = tuple(dict.fromkeys((*known.warnings, *candidate.warnings)))
            candidates[candidate.id] = replace(known, warnings=warnings)
        left_out.update(dict.fromkeys(part.left_out))
    return ProfileCandidates(candidates=tuple(candidates.values()), left_out=tuple(left_out))


def _for_mold_type(
    resolver: ProfileResolver,
    known: KnownInputs,
    entries: Iterable[Parameter | Preset | ProfileTable],
) -> tuple[str, ...]:
    """The entries that only their mold type, which is not the chosen one, keeps from matching."""
    assert resolver.profile is not None
    keys = []
    for entry in entries:
        mold_type = entry.applies_to.mold_type
        if mold_type in (None, known.mold_type):
            continue
        mold = resolver.profile.mold_class(mold_type)
        if known.mold is not None and mold is not None and mold != known.mold:
            continue
        others = entry.applies_to.model_copy(update={"mold_type": None, "mass_range_kg": None})
        # As if this mold type were the chosen one, which implies its kind of mold.
        query = _query(known, "gross_poured", mold=known.mold or mold, mold_type=None)
        if resolver.matches(others, query):
            keys.append(entry.entry_key)
    return tuple(dict.fromkeys(keys))
