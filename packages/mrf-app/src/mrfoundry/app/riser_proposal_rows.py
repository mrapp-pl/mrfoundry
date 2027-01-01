"""What the panel "Riser proposals" shows of a :class:`~mrfoundry.workflow.RiserProposals`.

:class:`ProposedPlaces` holds where the risers stand, as :func:`mrfoundry.workflow.place_risers`
found it.

The module has no Qt, no ``tr()`` and no formula: it picks the values that the panel shows, in
millimeters (rule 1), and says as an enum what the panel writes as a sentence. Every number is that
of :func:`mrfoundry.workflow.propose_risers`, with as many digits as ``mrf propose-risers`` prints.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from enum import Enum, auto
from typing import Final

from mrfoundry.app.number_text import localize_number
from mrfoundry.core.units import format_significant, m_to_mm
from mrfoundry.core.validity import RuleWarning, WarningCode
from mrfoundry.rules.riser import FEED_VOLUME_RATIO_QUANTITY
from mrfoundry.workflow import NoRiserPlace, ProposedRiser, RiserPlace, RiserProposals
from mrfoundry.workflow.risers import SizeDecision

__all__ = [
    "PlaceRow",
    "ProposalRow",
    "ProposedPlaces",
    "UnfedReason",
    "UnfedZone",
    "input_warnings",
    "proposal_rows",
    "quantities_without_source",
    "unfed_zones",
    "zone_list",
]

_RESULT_DIGITS: Final = 6
"""Significant digits of a length, as ``mrf propose-risers`` prints it."""


@dataclass(frozen=True)
class ProposedPlaces:
    """Where the risers of a proposal stand, for one mold top.

    Attributes:
        by_zone: The place of each riser, or why it has none, by the zone that carries it.
        overlaps: The pairs of zones whose risers overlap at their places.
        below_the_top: The zones whose risers end below the highest point of the casting.
    """

    by_zone: Mapping[int, RiserPlace | NoRiserPlace]
    overlaps: tuple[tuple[int, int], ...] = ()
    below_the_top: tuple[int, ...] = ()

    def place(self, zone: int) -> RiserPlace | None:
        """The place of the riser on ``zone``, or ``None`` when it has none."""
        place = self.by_zone.get(zone)
        return place if isinstance(place, RiserPlace) else None


@dataclass(frozen=True)
class PlaceRow:
    """Where one riser stands, lengths as texts in millimeters.

    Attributes:
        beside_mm: Distance of the riser axis from the hot spot.
        height_mm: Distance of the base from the hot spot along the axis, without a sign.
        is_below: Whether the base is below the hot spot.
        overlaps: The zones of the risers that this one overlaps, or an empty text.
        ends_below_top: Whether the riser ends below the highest point of the casting.
    """

    beside_mm: str
    height_mm: str
    is_below: bool
    overlaps: str
    ends_below_top: bool


@dataclass(frozen=True)
class ProposalRow:
    """One proposed riser, lengths as texts in millimeters.

    Attributes:
        zone: The zone that carries the riser.
        fed_zones: The zones it feeds, its own included.
        diameter_mm: Diameter, ``None`` for a riser without a size.
        height_mm: Height, ``None`` for a riser without a size.
        decided_by: What decided the size, or asked for a size that is not possible.
        sizing_zone: The zone whose modulus the riser has to outlast.
        needed_diameter_mm: For a riser without a size, the diameter that the feed volume or another
            zone asks for; ``None`` when no diameter keeps the margin.
        largest_diameter_mm: The largest diameter that keeps the margin; ``None`` in the same case.
        feed_volume_warnings: The warnings that the riser holds too little metal.
        place: Where the riser stands; ``None`` without a place or without a mold top.
        no_place: Why it has no place; ``None`` with a place or without a mold top.
        largest_base_mm: For a base that is too wide, the diameter of the largest that fits.
    """

    zone: int
    fed_zones: str
    diameter_mm: str | None
    height_mm: str | None
    decided_by: SizeDecision
    sizing_zone: int
    needed_diameter_mm: str | None
    largest_diameter_mm: str | None
    feed_volume_warnings: tuple[RuleWarning, ...]
    place: PlaceRow | None = None
    no_place: NoRiserPlace | None = None
    largest_base_mm: str | None = None

    @property
    def has_size(self) -> bool:
        return self.diameter_mm is not None


class UnfedReason(Enum):
    """Why no riser feeds a zone. The program chooses the risers, so there are only these two."""

    TOO_COARSE_GRID = auto()
    NO_MODULUS = auto()


@dataclass(frozen=True)
class UnfedZone:
    zone: int
    reason: UnfedReason


def zone_list(zones: tuple[int, ...]) -> str:
    return ", ".join(str(zone) for zone in zones)


def proposal_rows(
    proposals: RiserProposals, decimal_point: str, places: ProposedPlaces | None = None
) -> tuple[ProposalRow, ...]:
    """One row for every proposed riser, also for one without a size.

    ``places`` is ``None`` when none were looked for, because there is no mold top.
    """
    return tuple(_row(riser, decimal_point, places) for riser in proposals.risers)


def _place_mm(length_m: float, decimal_point: str) -> str:
    """A length of a place as ``mrf propose-risers`` prints it."""
    return localize_number(f"{m_to_mm(length_m):.1f}", decimal_point)


def _place_row(zone: int, places: ProposedPlaces, decimal_point: str) -> PlaceRow | None:
    place = places.place(zone)
    if place is None:
        return None
    others = tuple(
        second if first == zone else first
        for first, second in places.overlaps
        if zone in (first, second)
    )
    return PlaceRow(
        beside_mm=_place_mm(place.offset_m, decimal_point),
        height_mm=_place_mm(abs(place.height_m), decimal_point),
        is_below=place.height_m < 0.0,
        overlaps=zone_list(others),
        ends_below_top=zone in places.below_the_top,
    )


def _row(riser: ProposedRiser, decimal_point: str, places: ProposedPlaces | None) -> ProposalRow:
    def mm(length_m: float | None) -> str | None:
        if length_m is None:
            return None
        return localize_number(format_significant(m_to_mm(length_m), _RESULT_DIGITS), decimal_point)

    size, no_size = riser.riser, riser.no_size
    found = None if places is None else places.by_zone.get(riser.zone)
    no_place = found if isinstance(found, NoRiserPlace) else None
    largest_m = None if no_place is None else no_place.largest_diameter_m
    return ProposalRow(
        zone=riser.zone,
        fed_zones=zone_list(riser.fed_zones),
        diameter_mm=mm(None if size is None else size.diameter_m),
        height_mm=mm(None if size is None else size.height_m),
        decided_by=riser.decided_by,
        sizing_zone=riser.sizing_zone,
        needed_diameter_mm=mm(None if no_size is None else no_size.needed_diameter_m),
        largest_diameter_mm=mm(None if no_size is None else no_size.largest_diameter_m),
        feed_volume_warnings=tuple(
            warning for warning in riser.warnings if warning.quantity == FEED_VOLUME_RATIO_QUANTITY
        ),
        place=None if places is None else _place_row(riser.zone, places, decimal_point),
        no_place=no_place,
        largest_base_mm=None if largest_m is None else _place_mm(largest_m, decimal_point),
    )


def unfed_zones(proposals: RiserProposals) -> tuple[UnfedZone, ...]:
    """The zones that no riser feeds, each with the reason."""
    coarse = proposals.zones_on_too_coarse_a_grid
    return tuple(
        UnfedZone(zone, UnfedReason.TOO_COARSE_GRID if zone in coarse else UnfedReason.NO_MODULUS)
        for zone in proposals.unfed_zones
    )


def _rule_warnings(proposals: RiserProposals) -> tuple[RuleWarning, ...]:
    """The warnings of the rules about the inputs, which are the same for every riser."""
    return tuple(
        dict.fromkeys(
            warning
            for riser in proposals.risers
            for warning in riser.warnings
            if warning.quantity != FEED_VOLUME_RATIO_QUANTITY
        )
    )


def quantities_without_source(proposals: RiserProposals) -> tuple[str, ...]:
    """The quantities of the inputs that were given without a source."""
    return tuple(
        dict.fromkeys(
            warning.quantity
            for warning in _rule_warnings(proposals)
            if warning.code is WarningCode.MISSING_SOURCE
        )
    )


def input_warnings(proposals: RiserProposals) -> tuple[RuleWarning, ...]:
    """The other warnings about the inputs, such as a margin below 1."""
    return tuple(
        warning
        for warning in _rule_warnings(proposals)
        if warning.code is not WarningCode.MISSING_SOURCE
    )
