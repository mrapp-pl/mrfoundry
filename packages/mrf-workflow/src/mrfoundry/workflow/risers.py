"""Riser proposals for the feeding zones of a casting.

:func:`propose_risers` chooses the zones that get a riser and sizes one cylindrical riser for each
with the rules of :mod:`mrfoundry.rules.riser`. It has no formula and no number of its own for the
riser: the margin, the height-to-diameter ratio, the cooling end faces, the feed efficiency and the
shrinkage are inputs without a default, each with its source keys.

**Modulus of a zone.** The modulus ``V/A`` of the zone, or that of its thick part when the zone
warns that the thick part has a clearly higher one
(:attr:`~mrfoundry.workflow.FeedingZone.thick_part`). A zone with walls that the grid does not
resolve warns about them instead, and the modulus for a riser that this warning names counts
(:data:`~mrfoundry.analysis.modulus.MODULUS_UNRESOLVED_WALLS_QUANTITY`). When the zone warns that
the grid gives no modulus for a riser, the zone has none here
(:attr:`RiserProposals.zones_on_too_coarse_a_grid`). The volume is always that of
the whole zone. "Thickest" means the largest of these moduli.

**When a riser feeds a zone.** :func:`~mrfoundry.analysis.feeding.feeding_routes` gives the route
from the zone to a riser. The riser feeds the zone when

* the route crosses no gap between bodies, and
* no neck of the route solidifies before the metal behind it: the modulus of the neck is at least
  the largest modulus of the zones behind it, as seen from the riser.

That a route exists is not enough (:attr:`~mrfoundry.analysis.feeding.FeedingRoute.fed` says only
that): the thinnest bar between two blocks is a route. The modulus of a neck is that of a long
round bar with the radius of the neck, ``r / 2``
(:func:`~mrfoundry.analysis.modulus.shape_factor_modulus_m`), and ``r`` is the smallest radius that
the voxel grid allows
(:attr:`~mrfoundry.analysis.hot_spots.ZoneConnection.neck_radius_uncertainty_m`). When no bound is
known, for example because the grid joins bodies that nearly touch, no neck counts as thick enough.
This is a comparison of moduli with an assumption about the shape of the neck, not a rule
from the literature. A flat neck has up to twice the modulus of a round one, so the check can
propose a riser that is not needed. :class:`NeckModuli` gives the two moduli of every
decision, and the caller can choose the zones instead. A riser is never sized for a zone that fails
the check, so for such a zone the caller has to add its volume by hand.

Only the route of ``feeding_routes``, the one with the widest necks, is compared. When it leads
through a thicker zone, a shorter way with a narrower neck that would pass is not found: with risers
given by the caller, the zone is then listed as not fed. When the program chooses the zones, the
thicker one gets a riser first. A gap inside one zone is not seen here either: the zone counts as
one piece of metal, with one modulus, and only the warnings of the zones and routes name the gap.

**Which zones get a riser.** The thickest zone that no riser feeds gets one, the routes are found
again, and so on until every zone is fed. So the thickest zone of each body has a riser. A zone
without a modulus cannot be sized or compared; it stays in :attr:`RiserProposals.unfed_zones`.

**Size.** The largest modulus of the zones that the riser feeds, its own included, gives the
required modulus of the riser. The volume to feed is the sum of their volumes. When the riser of
that modulus holds too little metal, it is enlarged at the same height-to-diameter ratio to the
minimum volume of :func:`~mrfoundry.rules.riser.riser_feed_volume_check`. Cylinders of one ratio are
similar, so the modulus to ask for grows with the cube root of the volume.

**Contact with the zone.** A riser whose bottom does not cool stands on its zone with the whole
base. The zone, or its thick part when that sizes the riser, then loses the base as cooling surface
and gets a higher modulus (:func:`~mrfoundry.rules.riser.modulus_under_riser_m`). The riser gets the
smallest diameter that keeps the margin over this modulus
(:func:`~mrfoundry.rules.riser.riser_diameters_on_zone`); the other zones keep theirs. A wider riser
takes more surface, so there may be no such diameter, or the one that the other zones or the feed
volume ask for may be too large. The riser then has no size (:class:`NoRiserSize`). All this holds
for a base that lies on the zone as a whole. Whether a face has room for it is not checked here
(:func:`mrfoundry.workflow.place_risers` does that): a base wider than the face covers only the
face, so the calculated correction is then too large, and a riser without a size may still be
possible. The covered area is compared with the whole cooling surface of the zone, so in a wide,
thin zone the correction can be too small for the metal right under the riser. A riser whose bottom
cools stands on a neck; its contact is not known, and nothing is corrected.

**Not covered.** The feeding distance (:data:`FEEDING_DISTANCE_NOTE`), riser necks and sleeves.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any, Final, Literal

from mrfoundry.analysis.feeding import FeedingAnalysis, FeedingRoute, feeding_routes
from mrfoundry.analysis.modulus import (
    MODULUS_FOR_RISER_UNKNOWN_QUANTITY,
    MODULUS_UNRESOLVED_WALLS_QUANTITY,
    shape_factor_modulus_m,
)
from mrfoundry.core.validity import Result, RuleWarning
from mrfoundry.rules.riser import (
    FEED_VOLUME_RATIO_QUANTITY,
    CylindricalRiser,
    FeedVolumeCheck,
    MarginBasis,
    cylinder_modulus_m,
    modulus_under_riser_m,
    required_riser_modulus_m,
    riser_diameters_on_zone,
    riser_feed_volume_check,
    size_cylindrical_riser,
)
from mrfoundry.workflow.gating import SourcedValue
from mrfoundry.workflow.hot_spots import FeedingZone, FeedingZoneAnalysis

__all__ = [
    "FEEDING_DISTANCE_NOTE",
    "TOO_COARSE_GRID_REASON",
    "NeckModuli",
    "NoRiserSize",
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

TOO_COARSE_GRID_REASON: Final = (
    "the voxel grid is too coarse for the thin walls of the casting and gives no modulus for a "
    "riser; analyze again with a finer voxel spacing, if the cell limit allows one, or without a "
    "spacing, so that the program chooses it from the thinnest wall"
)
"""Why a zone of :attr:`RiserProposals.zones_on_too_coarse_a_grid` has no riser."""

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
class NeckModuli:
    """The two moduli that decide whether a neck lets a riser feed the zones behind it.

    Attributes:
        near_zone: The zone on the riser side of the neck.
        far_zone: The zone on the other side.
        neck_modulus_m: Modulus of the neck as a round bar of the smallest radius that the voxel
            grid allows (module docstring), or of the measured radius without ``bound_known``.
        zone: The zone with the largest modulus behind the neck, on the way to the zone in question.
        zone_modulus_m: The modulus of ``zone``.
        bound_known: Whether it is known how much smaller than measured the neck can be. If not,
            the neck does not feed.
    """

    near_zone: int
    far_zone: int
    neck_modulus_m: float
    zone: int
    zone_modulus_m: float
    bound_known: bool

    @property
    def feeds(self) -> bool:
        """Whether the neck solidifies no earlier than ``zone``."""
        return self.bound_known and self.neck_modulus_m >= self.zone_modulus_m


@dataclass(frozen=True)
class NoRiserSize:
    """Why no riser with its whole base on its zone keeps the margin over it.

    Attributes:
        needed_diameter_m: Diameter that the other zones or the feed volume ask for; ``None`` when
            no diameter at all keeps the margin.
        largest_diameter_m: Largest diameter that keeps the margin; ``None`` in the same case.
    """

    needed_diameter_m: float | None = None
    largest_diameter_m: float | None = None


@dataclass(frozen=True)
class ProposedRiser:
    """One riser with the zones it feeds.

    Attributes:
        zone: Label of the zone that carries the riser.
        position_m: Position of the hot spot of that zone, in meters. Not a place on the surface.
        fed_zones: Labels of the zones it feeds, ``zone`` included, in increasing order.
        fed_through: For each of ``fed_zones`` without the riser's own, the neck on its route that
            comes closest to blocking it.
        carrier_modulus_m: Modulus of ``zone`` without the riser (module docstring, "Modulus of a
            zone").
        carrier_modulus_with_riser_m: Modulus of ``zone`` with the riser on it; ``None`` when the
            bottom of the riser cools (no correction) or the riser has no size.
        sizing_zone: The zone of ``fed_zones`` with the largest modulus, ``zone`` with the riser on
            it when that is known.
        zone_modulus_m: That modulus.
        fed_volume_m3: Volume of all ``fed_zones``.
        required_modulus_m: Modulus the riser needs to outlast them, with the margin. When the
            contact decides the size, that of ``riser`` is equal to it but for rounding.
        riser: The dimensions; ``None`` when no size is possible (``no_size``).
        feed_volume: The feed volume check of ``riser``; ``None`` without one.
        decided_by: ``"modulus"``, or ``"feed volume"`` when the riser was enlarged for it.
        no_size: Why there is no size; ``None`` when there is one.
        warnings: Warnings of the rules. The check is not ``sufficient`` only when no riser volume
            is enough, and a warning says so.
        source_keys: Source keys of the inputs.
    """

    zone: int
    position_m: tuple[float, float, float]
    fed_zones: tuple[int, ...]
    fed_through: Mapping[int, NeckModuli]
    carrier_modulus_m: float
    carrier_modulus_with_riser_m: float | None
    sizing_zone: int
    zone_modulus_m: float
    fed_volume_m3: float
    required_modulus_m: float
    riser: CylindricalRiser | None
    feed_volume: FeedVolumeCheck | None
    decided_by: SizeDecision
    no_size: NoRiserSize | None
    warnings: tuple[RuleWarning, ...]
    source_keys: tuple[str, ...]


@dataclass(frozen=True, eq=False)
class RiserProposals:
    """The proposed risers of a casting (:func:`propose_risers`).

    Attributes:
        risers: One entry per riser, in the order of the zone labels.
        unfed_zones: Labels of the zones that no riser feeds. With zones chosen by the program,
            only those without a modulus.
        blocked_by: For a zone that the other risers do not feed because of a neck, that neck: for
            an unfed zone, and for a zone that got its riser because of it. No entry when there is
            another reason (the first riser of a body, a gap, no modulus, a zone that was given).
        zones_on_too_coarse_a_grid: Labels of the zones for which the voxel grid gives no modulus
            for a riser. No riser is sized for them, so they are in ``unfed_zones`` too.
        routes: The feeding routes to the riser zones, with their warnings.
        warnings: The warnings of the routes and of the rules, each once. Those of the zones stay
            with the :class:`~mrfoundry.workflow.FeedingZoneAnalysis`.
    """

    risers: tuple[ProposedRiser, ...]
    unfed_zones: tuple[int, ...]
    blocked_by: Mapping[int, NeckModuli]
    zones_on_too_coarse_a_grid: tuple[int, ...]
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
    too_coarse = tuple(zone.zone for zone in analysis.zones if _on_too_coarse_a_grid(zone))
    if riser_zones is None:
        if not known:
            if too_coarse:
                raise ValueError(f"no riser can be sized: {TOO_COARSE_GRID_REASON}")
            raise ValueError("no feeding zone has a modulus, so no riser can be sized")
        routes, blocked_by = _chosen_risers(analysis, known)
    else:
        given = tuple(riser_zones)
        if not given:
            raise ValueError("riser_zones is empty; leave it out to let the program choose")
        routes = feeding_routes(analysis.hot_spots, given)  # checks the labels
        for zone in routes.riser_zones:
            if zone in too_coarse:
                raise ValueError(
                    f"the riser on zone {zone} cannot be sized: {TOO_COARSE_GRID_REASON}"
                )
            if zone not in known:
                raise ValueError(f"zone {zone} has no modulus, so its riser cannot be sized")
        blocked_by = _blocking_necks(routes, known)
    feeder = _feeders(routes, known)

    zones = {zone.zone: zone for zone in analysis.zones}
    risers = tuple(
        _sized_riser(
            zones[riser_zone],
            tuple(zones[zone] for zone in sorted(feeder) if feeder[zone] == riser_zone),
            {
                route.zone: _closest(_neck_moduli(route, known))
                for route in routes.routes
                if feeder.get(route.zone) == riser_zone
            },
            known,
            inputs,
        )
        for riser_zone in sorted(routes.riser_zones)
    )
    return RiserProposals(
        risers=risers,
        unfed_zones=tuple(zone for zone in sorted(zones) if zone not in feeder),
        blocked_by=blocked_by,
        zones_on_too_coarse_a_grid=too_coarse,
        routes=routes,
        warnings=tuple(
            dict.fromkeys((*routes.warnings, *(w for riser in risers for w in riser.warnings)))
        ),
    )


def _sizing_modulus_m(zone: FeedingZone) -> float | None:
    """The modulus that sizes a riser for ``zone``; ``None`` when it has none."""
    if zone.modulus_m is None or zone.modulus_m <= 0.0 or _on_too_coarse_a_grid(zone):
        return None
    named_m = [
        warning.value
        for warning in zone.warnings
        if warning.quantity == MODULUS_UNRESOLVED_WALLS_QUANTITY and warning.value is not None
    ]
    if zone.thick_part is not None and zone.thick_part.modulus_m is not None:
        named_m.append(zone.thick_part.modulus_m)
    return max(named_m, default=zone.modulus_m)


def _on_too_coarse_a_grid(zone: FeedingZone) -> bool:
    """Whether a warning of the zone says that the grid gives no modulus for a riser."""
    return any(
        warning.quantity == MODULUS_FOR_RISER_UNKNOWN_QUANTITY
        or (warning.quantity == MODULUS_UNRESOLVED_WALLS_QUANTITY and warning.value is None)
        for warning in zone.warnings
    )


def _covered_area_m2(zone: FeedingZone, modulus_m: float) -> float:
    """The cooling surface that the base of a riser on ``zone`` takes a part of: the one that gives
    ``modulus_m`` with the volume of the thick part, or of the zone when it has none.

    That is the surface of the part or zone itself, unless a warning names a higher modulus: then
    the surface found on the grid is too large, for example with the roots of ribs in it."""
    part = zone.thick_part
    volume_m3 = part.volume_m3 if part is not None and part.volume_m3 > 0.0 else zone.volume_m3
    return volume_m3 / modulus_m


def _chosen_risers(
    analysis: FeedingZoneAnalysis, modulus_m: Mapping[int, float]
) -> tuple[FeedingAnalysis, dict[int, NeckModuli]]:
    """The routes to risers that feed every zone with a modulus, and the necks that decided them."""
    chosen: list[int] = []
    blocked_by: dict[int, NeckModuli] = {}
    blocking: dict[int, NeckModuli] = {}  # with the risers chosen so far
    unfed = set(modulus_m)
    while unfed:
        # The first of equal ones: the zone with the larger inscribed radius.
        zone = min(unfed, key=lambda zone: (-modulus_m[zone], zone))
        if zone in blocking:
            blocked_by[zone] = blocking[zone]
        chosen.append(zone)
        routes = feeding_routes(analysis.hot_spots, chosen)
        blocking = _blocking_necks(routes, modulus_m)
        unfed = set(modulus_m) - _feeders(routes, modulus_m).keys()
    return routes, blocked_by


def _feeders(routes: FeedingAnalysis, modulus_m: Mapping[int, float]) -> dict[int, int]:
    """For every zone that is fed, the zone of its riser."""
    feeder = {zone: zone for zone in routes.riser_zones}
    for route in routes.routes:
        if (
            route.riser_zone is not None
            and not route.gaps
            and all(zone in modulus_m for zone in route.zones)
            and all(neck.feeds for neck in _neck_moduli(route, modulus_m))
        ):
            feeder[route.zone] = route.riser_zone
    return feeder


def _blocking_necks(
    routes: FeedingAnalysis, modulus_m: Mapping[int, float]
) -> dict[int, NeckModuli]:
    """For every zone that only a neck keeps from being fed, the first such neck on its way."""
    blocked: dict[int, NeckModuli] = {}
    for route in routes.routes:
        if route.gaps or any(zone not in modulus_m for zone in route.zones):
            continue
        for neck in _neck_moduli(route, modulus_m):
            if not neck.feeds:
                blocked[route.zone] = neck
                break
    return blocked


def _neck_moduli(route: FeedingRoute, modulus_m: Mapping[int, float]) -> list[NeckModuli]:
    """The moduli compared at every neck of ``route``, from its zone to the riser."""
    necks: list[NeckModuli] = []
    behind = route.zone
    for zone, neck in zip(route.zones[:-1], route.necks, strict=True):
        if modulus_m[zone] > modulus_m[behind]:
            behind = zone
        below_m = neck.neck_radius_uncertainty_m
        radius_m = max(0.0, neck.neck_radius_m - (below_m or 0.0))
        necks.append(
            NeckModuli(
                near_zone=neck.near_zone,
                far_zone=neck.far_zone,
                neck_modulus_m=shape_factor_modulus_m(radius_m, "cylinder"),
                zone=behind,
                zone_modulus_m=modulus_m[behind],
                bound_known=below_m is not None,
            )
        )
    return necks


def _closest(necks: list[NeckModuli]) -> NeckModuli:
    """The neck that comes closest to blocking the route."""
    return min(necks, key=lambda neck: neck.neck_modulus_m / neck.zone_modulus_m)


def _sized_riser(
    zone: FeedingZone,
    fed: tuple[FeedingZone, ...],
    fed_through: Mapping[int, NeckModuli],
    modulus_m: Mapping[int, float],
    inputs: RiserInputs,
) -> ProposedRiser:
    moduli_m = {z.zone: modulus_m[z.zone] for z in fed}
    fed_volume_m3 = math.fsum(z.volume_m3 for z in fed)
    on_zone = not inputs.bottom_cools
    area_m2 = _covered_area_m2(zone, moduli_m[zone.zone])
    results: list[Result[Any]] = []  # their warnings and source keys belong to the riser

    needed_m = _required(max(moduli_m.values()), inputs).value
    largest_m = math.inf
    no_size: NoRiserSize | None = None
    if on_zone:
        allowed = riser_diameters_on_zone(
            _required(moduli_m[zone.zone], inputs).value,
            cooling_area_m2=area_m2,
            height_to_diameter=inputs.height_to_diameter.value,
            height_to_diameter_source_keys=inputs.height_to_diameter.source_keys,
            top_cools=inputs.top_cools,
        )
        results.append(allowed)
        if allowed.value is None:
            no_size = NoRiserSize()
        else:
            largest_m = allowed.value.largest_m
            smallest = cylinder_modulus_m(
                allowed.value.smallest_m,
                allowed.value.smallest_m * inputs.height_to_diameter.value,
                top_cools=inputs.top_cools,
                bottom_cools=False,
            )
            needed_m = max(needed_m, smallest.value)

    decided_by: SizeDecision = "modulus"
    riser: CylindricalRiser | None = None
    feed_volume: FeedVolumeCheck | None = None
    sized = _riser_of_modulus(needed_m, inputs)
    check = _feed_volume(sized.value, fed_volume_m3, inputs)
    minimum_m3 = check.value.minimum_riser_volume_m3
    if no_size is not None:
        # There is no riser to warn about, unless no riser volume at all is enough.
        kept = tuple(
            warning
            for warning in check.warnings
            if warning.quantity != FEED_VOLUME_RATIO_QUANTITY or minimum_m3 is None
        )
        results += (sized, check.model_copy(update={"warnings": kept}))
    else:
        if not check.value.sufficient and minimum_m3 is not None:
            decided_by = "feed volume"
            sized, check = _riser_of_volume(minimum_m3, sized.value, fed_volume_m3, inputs)
        results += (sized, check)
        if sized.value.diameter_m > largest_m:
            no_size = NoRiserSize(sized.value.diameter_m, largest_m)
        else:
            riser, feed_volume = sized.value, check.value
    with_riser_m: float | None = None
    if on_zone and riser is not None:
        with_riser_m = modulus_under_riser_m(
            moduli_m[zone.zone] * area_m2, area_m2, riser_diameter_m=riser.diameter_m
        ).value
        moduli_m[zone.zone] = with_riser_m
    sizing_zone = min(moduli_m, key=lambda label: (-moduli_m[label], label))
    required = _required(moduli_m[sizing_zone], inputs)
    results.insert(0, required)
    return ProposedRiser(
        zone=zone.zone,
        position_m=zone.position_m,
        fed_zones=tuple(z.zone for z in fed),
        fed_through=fed_through,
        carrier_modulus_m=modulus_m[zone.zone],
        carrier_modulus_with_riser_m=with_riser_m,
        sizing_zone=sizing_zone,
        zone_modulus_m=moduli_m[sizing_zone],
        fed_volume_m3=fed_volume_m3,
        required_modulus_m=required.value,
        riser=riser,
        feed_volume=feed_volume,
        decided_by=decided_by,
        no_size=no_size,
        warnings=tuple(
            dict.fromkeys(
                _naming_the_riser(warning, zone.zone)
                for result in results
                for warning in result.warnings
            )
        ),
        source_keys=tuple(dict.fromkeys(key for result in results for key in result.source_keys)),
    )


def _required(modulus_m: float, inputs: RiserInputs) -> Result[float]:
    """The modulus that a riser needs over a zone of ``modulus_m``."""
    exponent = inputs.chvorinov_exponent
    return required_riser_modulus_m(
        modulus_m,
        margin=inputs.margin.value,
        basis=inputs.margin_basis,
        source_keys=inputs.margin.source_keys,
        chvorinov_exponent=None if exponent is None else exponent.value,
        chvorinov_exponent_source_keys=() if exponent is None else exponent.source_keys,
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
