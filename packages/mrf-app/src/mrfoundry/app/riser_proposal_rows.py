"""What the panel "Riser proposals" shows of a :class:`~mrfoundry.workflow.RiserProposals`.

The module has no Qt, no ``tr()`` and no formula: it picks the values that the panel shows, in
millimeters (rule 1), and says as an enum what the panel writes as a sentence. Every number is that
of :func:`mrfoundry.workflow.propose_risers`, with as many digits as ``mrf propose-risers`` prints.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum, auto
from typing import Final

from mrfoundry.app.number_text import localize_number
from mrfoundry.core.units import format_significant, m_to_mm
from mrfoundry.core.validity import RuleWarning, WarningCode
from mrfoundry.rules.riser import FEED_VOLUME_RATIO_QUANTITY
from mrfoundry.workflow import ProposedRiser, RiserProposals
from mrfoundry.workflow.risers import SizeDecision

__all__ = [
    "ProposalRow",
    "UnfedReason",
    "UnfedZone",
    "input_warnings",
    "proposal_rows",
    "quantities_without_source",
    "route_warnings",
    "unfed_zones",
    "zone_list",
]

_RESULT_DIGITS: Final = 6
"""Significant digits of a length, as ``mrf propose-risers`` prints it."""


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


def proposal_rows(proposals: RiserProposals, decimal_point: str) -> tuple[ProposalRow, ...]:
    """One row for every proposed riser, also for one without a size."""
    return tuple(_row(riser, decimal_point) for riser in proposals.risers)


def _row(riser: ProposedRiser, decimal_point: str) -> ProposalRow:
    def mm(length_m: float | None) -> str | None:
        if length_m is None:
            return None
        return localize_number(format_significant(m_to_mm(length_m), _RESULT_DIGITS), decimal_point)

    size, no_size = riser.riser, riser.no_size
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


def route_warnings(proposals: RiserProposals) -> tuple[tuple[int | None, RuleWarning], ...]:
    """The warnings of the feeding routes, each with the zone it is about, or ``None``."""
    routes = proposals.routes
    of_zones = [(route.zone, warning) for route in routes.routes for warning in route.warnings]
    named = [warning for _, warning in of_zones]
    others = [(None, warning) for warning in routes.warnings if warning not in named]
    return tuple(dict.fromkeys((*of_zones, *others)))
