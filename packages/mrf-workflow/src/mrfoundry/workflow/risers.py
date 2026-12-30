"""Riser proposals for the feeding zones of a casting.

:func:`propose_risers` chooses the zones that get a riser and sizes one cylindrical riser for each
with the rules of :mod:`mrfoundry.rules.riser`. It has no formula and no number of its own for the
riser: the margin, the height-to-diameter ratio, the cooling end faces, the feed efficiency and the
shrinkage are inputs without a default, each with its source keys.

**Modulus of a zone.** The modulus ``V/A`` of the zone, or that of its thick part when the zone
warns that the thick part has a clearly higher one
(:data:`~mrfoundry.analysis.zone_block.ZONE_BLOCK_MODULUS_QUANTITY`). The volume is always that of
the whole zone. "Thickest" means the largest of these moduli.

**When a riser feeds a zone.** :func:`~mrfoundry.analysis.feeding.feeding_routes` gives the route
from the zone to a riser. The riser feeds the zone when

* the route crosses no gap between bodies, and
* no neck of the route solidifies before the metal behind it: the modulus of the neck is at least
  the largest modulus of the zones behind it, as seen from the riser.

That a route exists is not enough (:attr:`~mrfoundry.analysis.feeding.FeedingRoute.fed` says only
that): the thinnest bar between two blocks is a route. The modulus of a neck is that of a long
round bar with the radius of the neck, ``r / 2``
(:func:`~mrfoundry.analysis.modulus.shape_factor_modulus_m`). A flat neck has up to twice that, so
the check can propose a riser that is not needed; the caller can choose the zones instead. The
radius is the one measured on the voxel grid, which between flat walls is up to half a voxel too
small; that is on the same side.

**Which zones get a riser.** The thickest zone that no riser feeds gets one, the routes are found
again, and so on until every zone is fed. So the thickest zone of each body has a riser. A zone
without a modulus cannot be sized or compared; it stays in :attr:`RiserProposals.unfed_zones`.

**Size.** The largest modulus of the zones that the riser feeds, its own included, gives the
required modulus of the riser. The volume to feed is the sum of their volumes. When the riser of
that modulus holds too little metal, it is enlarged at the same height-to-diameter ratio to the
minimum volume of :func:`~mrfoundry.rules.riser.riser_feed_volume_check`. Cylinders of one ratio are
similar, so the modulus to ask for grows with the cube root of the volume.

**Not covered.** The feeding distance (:data:`FEEDING_DISTANCE_NOTE`), riser necks, sleeves, the
place of the riser on the casting, and the cooling surface that the riser takes from its zone.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Final, Literal

from mrfoundry.analysis.feeding import FeedingAnalysis, FeedingRoute, feeding_routes
from mrfoundry.analysis.modulus import shape_factor_modulus_m
from mrfoundry.analysis.zone_block import ZONE_BLOCK_MODULUS_QUANTITY
from mrfoundry.core.validity import Result, RuleWarning
from mrfoundry.rules.riser import (
    FEED_VOLUME_RATIO_QUANTITY,
    CylindricalRiser,
    FeedVolumeCheck,
    MarginBasis,
    required_riser_modulus_m,
    riser_feed_volume_check,
    size_cylindrical_riser,
)
from mrfoundry.workflow.gating import SourcedValue
from mrfoundry.workflow.hot_spots import FeedingZone, FeedingZoneAnalysis

__all__ = [
    "FEEDING_DISTANCE_NOTE",
    "ProposedRiser",
    "RiserInputs",
    "RiserProposals",
    "SizeDecision",
    "propose_risers",
]

SizeDecision = Literal["modulus", "feed volume"]
"""What decided the size of a riser."""

FEEDING_DISTANCE_NOTE: Final = (
    "the feeding distance is not checked, because the program has no data with a source for it: "
    "a zone that is listed as fed can be too far from its riser"
)
"""The limit that holds for every proposal; to be shown once with the results."""

_MAX_FLOAT_STEPS: Final = 64
"""Bound on the last-digit steps in :func:`_riser_of_volume`; numerical, not a physical constant.
The volume misses the minimum by a few rounding errors at most."""


@dataclass(frozen=True, kw_only=True)
class RiserInputs:
    """The values of the alloy, the riser type and the foundry practice; none has a default.

    Attributes:
        margin: Safety margin of the riser over the zone, dimensionless.
        margin_basis: What the margin multiplies: the modulus or the solidification time.
        chvorinov_exponent: Exponent of Chvorinov's rule on the ``"time"`` basis; ``None`` on the
            ``"modulus"`` basis.
        height_to_diameter: Height of the riser divided by its diameter.
        top_cools: Whether the top face of the riser gives off heat.
        bottom_cools: Whether the bottom face does.
        feed_efficiency: Largest fraction of the riser volume that the shrinkage cavity may take up.
        shrinkage: Volumetric shrinkage of the alloy on solidification, as a fraction.
    """

    margin: SourcedValue
    margin_basis: MarginBasis
    chvorinov_exponent: SourcedValue | None
    height_to_diameter: SourcedValue
    top_cools: bool
    bottom_cools: bool
    feed_efficiency: SourcedValue
    shrinkage: SourcedValue


@dataclass(frozen=True)
class ProposedRiser:
    """One riser with the zones it feeds.

    Attributes:
        zone: Label of the zone that carries the riser.
        position_m: Position of the hot spot of that zone, in meters. Not a place on the surface.
        fed_zones: Labels of the zones it feeds, ``zone`` included, in increasing order.
        sizing_zone: The zone of ``fed_zones`` with the largest modulus.
        zone_modulus_m: That modulus (module docstring, "Modulus of a zone").
        fed_volume_m3: Volume of all ``fed_zones``.
        required_modulus_m: Modulus the riser needs to outlast them, with the margin.
        riser: The dimensions.
        feed_volume: The feed volume check of ``riser``.
        decided_by: ``"modulus"``, or ``"feed volume"`` when the riser was enlarged for it.
        warnings: Warnings of the rules. The check is not ``sufficient`` only when no riser volume
            is enough, and a warning says so.
        source_keys: Source keys of the inputs.
    """

    zone: int
    position_m: tuple[float, float, float]
    fed_zones: tuple[int, ...]
    sizing_zone: int
    zone_modulus_m: float
    fed_volume_m3: float
    required_modulus_m: float
    riser: CylindricalRiser
    feed_volume: FeedVolumeCheck
    decided_by: SizeDecision
    warnings: tuple[RuleWarning, ...]
    source_keys: tuple[str, ...]


@dataclass(frozen=True, eq=False)
class RiserProposals:
    """The proposed risers of a casting (:func:`propose_risers`).

    Attributes:
        risers: One entry per riser, in the order of the zone labels.
        unfed_zones: Labels of the zones that no riser feeds. With zones chosen by the program,
            only those without a modulus.
        routes: The feeding routes to the riser zones, with their warnings.
        warnings: The warnings of the routes and of the rules, each once. Those of the zones stay
            with the :class:`~mrfoundry.workflow.FeedingZoneAnalysis`.
    """

    risers: tuple[ProposedRiser, ...]
    unfed_zones: tuple[int, ...]
    routes: FeedingAnalysis
    warnings: tuple[RuleWarning, ...]


def propose_risers(
    analysis: FeedingZoneAnalysis,
    inputs: RiserInputs,
    *,
    riser_zones: Iterable[int] | None = None,
) -> RiserProposals:
    """Propose the risers of a casting (module docstring).

    Args:
        analysis: The hot spots and feeding zones (:func:`~mrfoundry.workflow.analyze_hot_spots`).
        inputs: The values of the alloy, the riser type and the foundry practice.
        riser_zones: Labels of the zones that carry a riser; ``None`` lets the program choose them.
            The zones that these risers do not feed are then in ``unfed_zones``.

    Raises:
        TypeError: a riser zone is not an integer, or an input is not a number.
        ValueError: ``riser_zones`` is empty, or one of them is not a zone of the analysis or has no
            modulus; no zone of the casting has a modulus; or a rule refuses an input.
    """
    modulus_m = {zone.zone: _sizing_modulus_m(zone) for zone in analysis.zones}
    known = {zone: value for zone, value in modulus_m.items() if value is not None}
    if riser_zones is None:
        if not known:
            raise ValueError("no feeding zone has a modulus, so no riser can be sized")
        routes, feeder = _chosen_risers(analysis, known)
    else:
        given = tuple(riser_zones)
        if not given:
            raise ValueError("riser_zones is empty; leave it out to let the program choose")
        routes = feeding_routes(analysis.hot_spots, given)  # checks the labels
        for zone in routes.riser_zones:
            if zone not in known:
                raise ValueError(f"zone {zone} has no modulus, so its riser cannot be sized")
        feeder = _feeders(routes, known)

    zones = {zone.zone: zone for zone in analysis.zones}
    risers = tuple(
        _sized_riser(
            zones[riser_zone],
            tuple(zones[zone] for zone in sorted(feeder) if feeder[zone] == riser_zone),
            known,
            inputs,
        )
        for riser_zone in sorted(routes.riser_zones)
    )
    return RiserProposals(
        risers=risers,
        unfed_zones=tuple(zone for zone in sorted(zones) if zone not in feeder),
        routes=routes,
        warnings=tuple(
            dict.fromkeys((*routes.warnings, *(w for riser in risers for w in riser.warnings)))
        ),
    )


def _sizing_modulus_m(zone: FeedingZone) -> float | None:
    """The modulus that sizes a riser for ``zone``; ``None`` when it has none."""
    if zone.modulus_m is None or zone.modulus_m <= 0.0:
        return None
    for warning in zone.warnings:
        if warning.quantity == ZONE_BLOCK_MODULUS_QUANTITY and warning.value is not None:
            return max(zone.modulus_m, warning.value)
    return zone.modulus_m


def _chosen_risers(
    analysis: FeedingZoneAnalysis, modulus_m: Mapping[int, float]
) -> tuple[FeedingAnalysis, dict[int, int]]:
    """The routes to the risers that feed every zone with a modulus, and the feeder of each."""
    chosen: list[int] = []
    unfed = set(modulus_m)
    while unfed:
        # The first of equal ones: the zone with the larger inscribed radius.
        chosen.append(min(unfed, key=lambda zone: (-modulus_m[zone], zone)))
        routes = feeding_routes(analysis.hot_spots, chosen)
        feeder = _feeders(routes, modulus_m)
        unfed = set(modulus_m) - feeder.keys()
    return routes, feeder


def _feeders(routes: FeedingAnalysis, modulus_m: Mapping[int, float]) -> dict[int, int]:
    """For every zone that is fed, the zone of its riser."""
    feeder = {zone: zone for zone in routes.riser_zones}
    for route in routes.routes:
        if route.riser_zone is not None and _is_fed(route, modulus_m):
            feeder[route.zone] = route.riser_zone
    return feeder


def _is_fed(route: FeedingRoute, modulus_m: Mapping[int, float]) -> bool:
    """Whether every neck of ``route`` outlasts the metal behind it (module docstring)."""
    if not route.fed or route.gaps:
        return False
    behind_m = 0.0
    for zone, neck in zip(route.zones[:-1], route.necks, strict=True):
        if zone not in modulus_m:
            return False
        behind_m = max(behind_m, modulus_m[zone])
        if shape_factor_modulus_m(neck.neck_radius_m, "cylinder") < behind_m:
            return False
    return True


def _sized_riser(
    zone: FeedingZone,
    fed: tuple[FeedingZone, ...],
    modulus_m: Mapping[int, float],
    inputs: RiserInputs,
) -> ProposedRiser:
    sizing_zone = min((z.zone for z in fed), key=lambda label: (-modulus_m[label], label))
    fed_volume_m3 = math.fsum(z.volume_m3 for z in fed)
    exponent = inputs.chvorinov_exponent
    required = required_riser_modulus_m(
        modulus_m[sizing_zone],
        margin=inputs.margin.value,
        basis=inputs.margin_basis,
        source_keys=inputs.margin.source_keys,
        chvorinov_exponent=None if exponent is None else exponent.value,
        chvorinov_exponent_source_keys=() if exponent is None else exponent.source_keys,
    )
    sized = _riser_of_modulus(required.value, inputs)
    check = _feed_volume(sized.value, fed_volume_m3, inputs)
    decided_by: SizeDecision = "modulus"
    minimum_m3 = check.value.minimum_riser_volume_m3
    if not check.value.sufficient and minimum_m3 is not None:
        decided_by = "feed volume"
        sized, check = _riser_of_volume(minimum_m3, sized.value, fed_volume_m3, inputs)
    return ProposedRiser(
        zone=zone.zone,
        position_m=zone.position_m,
        fed_zones=tuple(z.zone for z in fed),
        sizing_zone=sizing_zone,
        zone_modulus_m=modulus_m[sizing_zone],
        fed_volume_m3=fed_volume_m3,
        required_modulus_m=required.value,
        riser=sized.value,
        feed_volume=check.value,
        decided_by=decided_by,
        warnings=(
            *required.warnings,
            *sized.warnings,
            *(_naming_the_riser(warning, zone.zone) for warning in check.warnings),
        ),
        source_keys=tuple(
            dict.fromkeys((*required.source_keys, *sized.source_keys, *check.source_keys))
        ),
    )


def _naming_the_riser(warning: RuleWarning, zone: int) -> RuleWarning:
    """The warning that a riser holds too little metal, with the zone of the riser."""
    if warning.quantity != FEED_VOLUME_RATIO_QUANTITY:
        return warning
    return warning.model_copy(update={"message": f"riser on zone {zone}: {warning.message}"})


def _riser_of_modulus(modulus_m: float, inputs: RiserInputs) -> Result[CylindricalRiser]:
    return size_cylindrical_riser(
        modulus_m,
        height_to_diameter=inputs.height_to_diameter.value,
        height_to_diameter_source_keys=inputs.height_to_diameter.source_keys,
        top_cools=inputs.top_cools,
        bottom_cools=inputs.bottom_cools,
    )


def _feed_volume(
    riser: CylindricalRiser, fed_volume_m3: float, inputs: RiserInputs
) -> Result[FeedVolumeCheck]:
    return riser_feed_volume_check(
        riser.volume_m3,
        fed_volume_m3,
        feed_efficiency=inputs.feed_efficiency.value,
        feed_efficiency_source_keys=inputs.feed_efficiency.source_keys,
        shrinkage=inputs.shrinkage.value,
        shrinkage_source_keys=inputs.shrinkage.source_keys,
    )


def _riser_of_volume(
    minimum_m3: float, small: CylindricalRiser, fed_volume_m3: float, inputs: RiserInputs
) -> tuple[Result[CylindricalRiser], Result[FeedVolumeCheck]]:
    """``small`` enlarged at its height-to-diameter ratio until the feed volume check passes."""
    modulus_m = small.modulus_m * math.cbrt(minimum_m3 / small.volume_m3)
    for _ in range(_MAX_FLOAT_STEPS):
        sized = _riser_of_modulus(modulus_m, inputs)
        check = _feed_volume(sized.value, fed_volume_m3, inputs)
        if check.value.sufficient:
            break
        modulus_m = math.nextafter(modulus_m, math.inf)
    return sized, check
