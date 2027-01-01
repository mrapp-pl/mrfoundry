"""Convergence of the feeding routes: the routes at h compared with those at h/2 (issue #2491).

:func:`mrfoundry.analysis.hot_spot_convergence.compare_hot_spots` compares the hot spots and the
necks of two grids of one casting. It knows no risers, so it cannot tell whether a zone is fed
the same way on both. When two ways to a riser are nearly equally wide, a small change of the necks
can turn the route of :mod:`.feeding` to the other way, which can pass a much larger hot spot, and
so change the **deficit**, the padding that the Heuvers check asks for.

:func:`compare_feeding_routes` takes the routes at h and that comparison, carries the riser zones
over to the grid at h/2 by the matched hot spots, finds the routes there and compares them zone by
zone. The verdict (:attr:`FeedingRouteComparison.agrees`) is separate from that of the hot spots and
necks, because it depends on where the risers are.

What counts as a difference
---------------------------

* **The zone is fed on one grid only.** This is always a difference. When the route leads across a
  gap between two bodies and the other grid keeps a body near the zone apart, the warning says so.
* **The largest deficit** of the route. Each grid allows a range for the true value. With ``r`` the
  radius of the hot spot behind a neck, ``k`` the neck radius and ``g`` the voxel diagonal, the true
  hot spot radius is not below ``r`` and at most ``g / 2`` above it, and the true neck radius is at
  most ``g / 2`` above ``k`` (``neck_radius_uncertainty_above_m``) and at most
  ``neck_radius_uncertainty_m`` below it (:mod:`.feeding`, step 5). So the true largest deficit lies
  between the largest ``r - k - g / 2`` (or 0) and the largest ``r - k`` plus ``deficit_error_m`` of
  the necks. The **deficit limit** is the largest change that is no difference:

  * *Same route.* The two ranges are for one and the same value, so the grids agree when the ranges
    share a value. The limit is the way from the larger deficit down to the lower end of its range,
    plus the way from the smaller one up to the upper end of its own.
  * *Another route.* The ranges are for two different ways, so a shared value proves nothing. The
    limit is ``max_deficit_error_m`` of the smaller deficit: how much more the grid with that
    deficit says can be needed at most. Beyond it, the other grid contradicts that statement.

  The rounding error of the radii is added to both. A change within that error and the
  rounding of the coordinates has no direction, so the smaller of the limits for the two directions
  is given: it holds whichever way the deficit goes, and is the same for a file in another length
  unit (issue #2954).
* **The route itself**, that is its zones and the riser zone it ends at, is reported, but a change
  is no difference by itself. Where zones meet around a point, the position of the grid decides
  which of them touch, and a route can gain or lose a zone without a change of the padding that is
  needed.

**Why the deficit changed.** When it differs and the route changed, the warning names the cause if
the grids show it:

* *Two ways of nearly equal width.* The ways of the two routes are measured on one grid, at h/2 if
  both exist there, otherwise at h, without the necks that both share: those do not decide which way
  is wider. A ball that stays in the zones of a way whose narrowest neck has the radius ``b`` can
  have a radius from ``sqrt(b^2 - g^2 / 4)`` (0 for ``b <= g / 2``) to ``b + g / 2``
  (:mod:`.hot_spots`, "Neck radius"; the bounds hold for the zones of one way as for all of them).
  When the two ranges share a value, the grid cannot tell which way is wider.
* *A zone on one of the routes that exists on one grid only.*
* *Zones that touch on one grid only.* Neither grid has both ways, so their widths cannot be
  compared.

When a route leads across a gap between two bodies (:mod:`.feeding`, step 7), the warning says so
and does not advise padding: that does not close a gap.

:attr:`RouteComparison.change` holds the same cause as a value, for a program that writes its own
text.

It also names the hot spot behind the larger deficit when that is not the hot spot of the fed zone:
a riser there is an alternative to the padding.

Not checked
-----------

The routes are not compared at all when a riser zone has no match at h/2, also when other riser
zones have one: without it the routes at h/2 would answer another question. The same holds when the
routes at h come from zones other than those of the comparison (an analysis stored by an older
version). On the field of a bare grid the deficit has no range, so only "fed on one grid only" is
checked. In all these cases one warning gives the number of zones whose deficit was not checked. A
zone of either grid without a match has a warning of its own in the comparison of the hot spots; it
is listed (:attr:`FeedingRouteComparison.unmatched_zones`,
:attr:`FeedingRouteComparison.unmatched_fine_zones`), not compared.

A zone that agrees can still have a second way of nearly equal width that neither grid chose.

All quantities are SI. Nothing here is a physical constant.
"""

from __future__ import annotations

import itertools
import math
from dataclasses import dataclass, replace
from enum import StrEnum
from typing import Any, Final, Literal

from mrfoundry.analysis._provenance import warning_provenance
from mrfoundry.analysis.feeding import FeedingAnalysis, FeedingRoute, feeding_routes
from mrfoundry.analysis.hot_spot_convergence import HotSpotComparison, coordinate_rounding_m
from mrfoundry.analysis.hot_spots import HotSpotAnalysis, ZoneConnection
from mrfoundry.core.validity import RuleWarning, ValidityRange, WarningCode

__all__ = [
    "FEEDING_CONVERGENCE_METHOD",
    "FEEDING_CONVERGENCE_VERSION",
    "FEEDING_DEFICIT_CHANGE_ACROSS_GAP_QUANTITY",
    "FEEDING_DEFICIT_CHANGE_QUANTITY",
    "FEEDING_FED_ON_ONE_GRID_QUANTITY",
    "FEEDING_GAP_ON_ONE_GRID_QUANTITY",
    "FEEDING_ROUTES_UNCHECKED_QUANTITY",
    "FeedingRouteComparison",
    "Grid",
    "OneGridContact",
    "OneGridZone",
    "RouteChange",
    "RouteChangeCause",
    "RouteComparison",
    "compare_feeding_routes",
]

FEEDING_CONVERGENCE_METHOD: Final = "mrfoundry.analysis.feeding_convergence.compare_feeding_routes"
"""Name of the comparison recorded in the provenance."""

FEEDING_CONVERGENCE_VERSION: Final = "2"
"""Version of the comparison. Bump it whenever the same two analyses and risers would give a
different verdict or other warnings."""

FEEDING_DEFICIT_CHANGE_QUANTITY: Final = "feeding_deficit_change"
"""Quantity name of the warning about a zone whose largest deficit changes by more than its limit
(the size of the change in meters, valid up to the limit)."""

FEEDING_DEFICIT_CHANGE_ACROSS_GAP_QUANTITY: Final = "feeding_deficit_change_across_gap"
"""Quantity name of the same warning when a route leads across a gap between two separate bodies
that the grid joined; value and limit are the same."""

FEEDING_FED_ON_ONE_GRID_QUANTITY: Final = "feeding_fed_on_one_grid"
"""Quantity name of the warning about a zone that is fed on one grid only; its value is the largest
deficit of the zone on that grid, in meters."""

FEEDING_GAP_ON_ONE_GRID_QUANTITY: Final = "feeding_gap_on_one_grid"
"""Quantity name of the same warning when a gap between two separate bodies, which only one of the
grids joins, makes the difference; its value is the gap in meters, the widest one when there are
several such gaps on the route."""

FEEDING_ROUTES_UNCHECKED_QUANTITY: Final = "feeding_routes_unchecked"
"""Quantity name of the one warning about zones whose deficit was not checked; its value is their
number."""


Grid = Literal["h", "h/2"]
"""The grid that a cause is about."""


class RouteChangeCause(StrEnum):
    """Why the route and its deficit changed with the grid (module docstring, "Why the deficit
    changed")."""

    EQUAL_WAYS = "equal_ways"
    """Two ways to a riser are nearly equally wide; they can end at different risers."""
    ONE_GRID_ZONES = "one_grid_zones"
    """Zones on the routes exist on one grid only (:attr:`RouteChange.zones`)."""
    ONE_GRID_CONTACTS = "one_grid_contacts"
    """Zones on the routes touch on one grid only (:attr:`RouteChange.contacts`)."""


@dataclass(frozen=True)
class OneGridZone:
    """A zone without a counterpart: its label on the grid ``grid``, the only one that has it."""

    zone: int
    grid: Grid


@dataclass(frozen=True)
class OneGridContact:
    """Two zones that touch only on the grid ``grid``, the smaller label first. Both labels are
    those at h, whichever grid it is."""

    zones: tuple[int, int]
    grid: Grid


@dataclass(frozen=True)
class RouteChange:
    """The cause of a changed route.

    Attributes:
        cause: Which of the cases it is.
        zones: The zones that exist on one grid only, those at h first, each in the order of its
            route; empty in the other cases.
        contacts: The zones that touch on one grid only, likewise.
    """

    cause: RouteChangeCause
    zones: tuple[OneGridZone, ...] = ()
    contacts: tuple[OneGridContact, ...] = ()

    @property
    def text(self) -> str:
        """The cause in the words of the warning."""
        if self.cause is RouteChangeCause.EQUAL_WAYS:
            return "two ways to a riser are nearly equally wide"
        if self.cause is RouteChangeCause.ONE_GRID_ZONES:
            return ", ".join(
                f"zone {one.zone} at {one.grid} has no counterpart at "
                f"{'h/2' if one.grid == 'h' else 'h'}"
                for one in self.zones
            )
        touching = ", ".join(
            f"{one.zones[0]} and {one.zones[1]} only at {one.grid}" for one in self.contacts
        )
        return f"zones that touch on one grid only: {touching}"

    def to_provenance(self) -> dict[str, Any]:
        """JSON-serializable record."""
        return {
            "cause": self.cause.value,
            "zones": [{"zone": one.zone, "grid": one.grid} for one in self.zones],
            "contacts": [{"zones": list(one.zones), "grid": one.grid} for one in self.contacts],
        }


@dataclass(frozen=True)
class RouteComparison:
    """The routes of one zone at h and h/2.

    Attributes:
        coarse: The route at h.
        fine: The route of the matched zone at h/2.
        fine_zones: The zones of ``fine`` in the labels at h; ``None`` for a zone without a match.
        limit_m: The largest change of the deficit that is no difference (module docstring, "What
            counts as a difference"); ``None`` when unfed or on the field of a bare grid.
        change: Why the deficit differs, if the grids show it (module docstring); otherwise
            ``None``.
        warning: The warning (rule 11) when the grids disagree, otherwise ``None``.
    """

    coarse: FeedingRoute
    fine: FeedingRoute
    fine_zones: tuple[int | None, ...]
    limit_m: float | None
    change: RouteChange | None = None
    warning: RuleWarning | None = None

    @property
    def cause(self) -> str | None:
        """The text of :attr:`change`, as in the warning."""
        return None if self.change is None else self.change.text

    @property
    def same_route(self) -> bool:
        """Whether both routes go through the same matched zones, in the same order."""
        return self.fine_zones == self.coarse.zones

    @property
    def coarse_range_m(self) -> tuple[float, float] | None:
        """Lowest and highest true largest deficit of ``coarse``; ``None`` without bounds."""
        return _deficit_range_m(self.coarse)

    @property
    def fine_range_m(self) -> tuple[float, float] | None:
        """The same for ``fine``."""
        return _deficit_range_m(self.fine)

    @property
    def fine_route_text(self) -> str:
        """The route at h/2 in the zone labels at h; a zone without a match in its own label."""
        return " -> ".join(self._fine_zone_texts)

    @property
    def _fine_zone_texts(self) -> list[str]:
        return [
            f"[{fine} at h/2]" if zone is None else str(zone)
            for zone, fine in zip(self.fine_zones, self.fine.zones, strict=True)
        ]

    @property
    def deficit_change_m(self) -> float | None:
        """Largest deficit at h/2 minus that at h; ``None`` unless the zone is fed on both."""
        if not (self.coarse.fed and self.fine.fed):
            return None
        return self.fine.max_deficit_m - self.coarse.max_deficit_m

    @property
    def agrees(self) -> bool | None:
        """Whether the two grids agree (module docstring); ``None`` when the deficit has no
        limit."""
        if self.coarse.fed != self.fine.fed:
            return False
        if self.deficit_change_m is None:  # unfed on both
            return True
        return None if self.limit_m is None else abs(self.deficit_change_m) <= self.limit_m

    def to_provenance(self) -> dict[str, Any]:
        """JSON-serializable record of the comparison; the routes are named by their zones."""
        return {
            "zone": {"coarse": self.coarse.zone, "fine": self.fine.zone},
            "zones": {"coarse": list(self.coarse.zones), "fine": list(self.fine.zones)},
            "fed": {"coarse": self.coarse.fed, "fine": self.fine.fed},
            "same_route": self.same_route,
            "max_deficit_m": {
                "coarse": self.coarse.max_deficit_m if self.coarse.fed else None,
                "fine": self.fine.max_deficit_m if self.fine.fed else None,
            },
            "deficit_change_m": self.deficit_change_m,
            "limit_m": self.limit_m,
            "cause": self.cause,
            "change": None if self.change is None else self.change.to_provenance(),
            "agrees": self.agrees,
        }


@dataclass(frozen=True, eq=False)
class FeedingRouteComparison:
    """Feeding routes at h and h/2 (:func:`compare_feeding_routes`).

    Attributes:
        riser_zones: The riser zones at h.
        fine: The routes at h/2; ``None`` when they were not compared.
        routes: The zones without a riser that have a match at h/2, in the order of their labels
            at h; empty when they were not compared.
        unmatched_zones: The zones at h that have no match at h/2, without the riser zones. When the
            check found other zones than the analysis, the riser labels mean nothing there and no
            zone is left out.
        unmatched_fine_zones: The zones at h/2 that have no match at h, in the labels at h/2.
        not_compared: Why no route was compared, or ``None``.
        warnings: Warnings (rule 11): one per zone on which the grids disagree, then the number of
            zones whose deficit was not checked.
    """

    riser_zones: tuple[int, ...]
    fine: FeedingAnalysis | None
    routes: tuple[RouteComparison, ...]
    unmatched_zones: tuple[int, ...]
    unmatched_fine_zones: tuple[int, ...] = ()
    not_compared: str | None = None
    warnings: tuple[RuleWarning, ...] = ()

    @property
    def agrees(self) -> bool | None:
        """``False`` when the grids disagree on a zone; otherwise ``None`` when a zone was not
        checked or has no match, and ``True`` when all agree."""
        verdicts = [route.agrees for route in self.routes]
        if False in verdicts:
            return False
        unmatched = self.unmatched_zones or self.unmatched_fine_zones
        if self.not_compared is not None or unmatched or None in verdicts:
            return None
        return True

    def to_provenance(self) -> dict[str, Any]:
        """JSON-serializable record of the comparison and its warnings."""
        return {
            "method": FEEDING_CONVERGENCE_METHOD,
            "version": FEEDING_CONVERGENCE_VERSION,
            "riser_zones": {
                "coarse": list(self.riser_zones),
                "fine": None if self.fine is None else list(self.fine.riser_zones),
            },
            "agrees": self.agrees,
            "not_compared": self.not_compared,
            "unmatched_zones": {
                "coarse": list(self.unmatched_zones),
                "fine": list(self.unmatched_fine_zones),
            },
            "routes": [route.to_provenance() for route in self.routes],
            "warnings": [warning_provenance(w) for w in self.warnings],
        }


def _deficit_range_m(route: FeedingRoute) -> tuple[float, float] | None:
    """Lowest and highest true largest deficit of a route (module docstring)."""
    if route.max_deficit_error_m is None:
        return None
    lowest_m = 0.0
    for neck in route.necks:
        assert neck.neck_radius_uncertainty_above_m is not None  # both bounds or none
        lowest_m = max(lowest_m, neck.deficit_m - neck.neck_radius_uncertainty_above_m)
    return lowest_m, route.max_deficit_m + route.max_deficit_error_m


def _rounding_m(analysis: HotSpotAnalysis, route: FeedingRoute) -> float:
    """Bound on the rounding error of the largest deficit: that of its two radii."""
    return max(
        math.fsum(
            analysis.field.rounding_rtol(radius_m) * radius_m
            for radius_m in (neck.far_peak_radius_m, neck.neck_radius_m)
        )
        for neck in route.necks
    )


def _necks(analysis: HotSpotAnalysis) -> dict[tuple[int, int] | None, ZoneConnection]:
    return {(c.zone_a, c.zone_b): c for c in analysis.connections}


def _pairs(way: tuple[int | None, ...]) -> list[tuple[int, int] | None]:
    """The zones joined by each neck of a way, the smaller label first; ``None`` where one of them
    has no label."""
    return [
        None if a is None or b is None else (min(a, b), max(a, b))
        for a, b in itertools.pairwise(way)
    ]


def _equal_ways(
    analysis: HotSpotAnalysis, way: tuple[int | None, ...], other: tuple[int | None, ...]
) -> bool | None:
    """Whether ``analysis`` cannot tell which of two ways is wider, by the necks that they do not
    share (module docstring); ``None`` when it does not have both ways or its field has no
    bounds."""
    necks = _necks(analysis)
    pairs, other_pairs = set(_pairs(way)), set(_pairs(other))
    if not pairs | other_pairs <= necks.keys():
        return None
    half_diagonal_m = math.hypot(*analysis.field.grid.spacing_m) / 2
    ranges: list[tuple[float, float]] = []
    for own in (pairs - other_pairs, other_pairs - pairs):
        neck = min((necks[pair] for pair in own), key=lambda neck: neck.neck_radius_m, default=None)
        if neck is None or neck.neck_radius_uncertainty_m is None:
            return None
        radius_m = neck.neck_radius_m
        ranges.append((radius_m - neck.neck_radius_uncertainty_m, radius_m + half_diagonal_m))
    (low_m, high_m), (other_low_m, other_high_m) = ranges
    return low_m <= other_high_m and other_low_m <= high_m


def _change(
    coarse: HotSpotAnalysis, fine: HotSpotAnalysis, route: RouteComparison, to_fine: dict[int, int]
) -> RouteChange | None:
    """Why the two routes differ, if the grids show it (module docstring)."""
    coarse_way = tuple(to_fine.get(zone) for zone in route.coarse.zones)
    equal = _equal_ways(fine, coarse_way, route.fine.zones)
    if equal is None:
        equal = _equal_ways(coarse, route.fine_zones, route.coarse.zones)
    if equal:
        return RouteChange(RouteChangeCause.EQUAL_WAYS)
    sides: tuple[tuple[tuple[int, ...], tuple[int | None, ...], Grid], ...] = (
        (route.coarse.zones, coarse_way, "h"),
        (route.fine.zones, route.fine_zones, "h/2"),
    )
    lost = tuple(
        OneGridZone(zone, on)
        for zones, matches, on in sides
        for zone, match in zip(zones, matches, strict=True)
        if match is None
    )
    if lost:
        return RouteChange(RouteChangeCause.ONE_GRID_ZONES, zones=lost)
    # In the labels at h: every zone on the two routes has a match.
    ways: tuple[
        tuple[tuple[int | None, ...], tuple[int | None, ...], Grid, HotSpotAnalysis], ...
    ] = (
        (route.coarse.zones, coarse_way, "h", fine),
        (route.fine_zones, route.fine_zones, "h/2", coarse),
    )
    contacts = tuple(
        OneGridContact((min(a, b), max(a, b)), on)
        for way, matched_way, on, analysis in ways
        for (a, b), pair in zip(itertools.pairwise(way), _pairs(matched_way), strict=True)
        if a is not None and b is not None and pair not in _necks(analysis)
    )
    return RouteChange(RouteChangeCause.ONE_GRID_CONTACTS, contacts=contacts) if contacts else None


def _past_hot_spot(route: FeedingRoute, zone_texts: list[str]) -> str:
    """Names the hot spot behind the largest deficit when it is not that of the fed zone: a riser
    there is another way to avoid the padding."""
    worst = max(route.necks, key=lambda neck: neck.deficit_m)
    if worst.far_peak_zone == route.zone:
        return ""
    return f", past hot spot {zone_texts[route.zones.index(worst.far_peak_zone)]}"


def _route_warning(
    route: RouteComparison, joined_on_other: frozenset[tuple[int, int]] | None = None
) -> RuleWarning | None:
    """The warning of a route that does not agree. ``joined_on_other`` are the pairs of bodies that
    the grid on which the zone is unfed joins, if the mesh tells them."""
    if route.agrees is not False:
        return None
    zone = route.coarse.zone
    coarse_path = " -> ".join(map(str, route.coarse.zones))
    if route.coarse.fed != route.fine.fed:
        fed, grid, other = (
            (route.coarse, "h", "h/2") if route.coarse.fed else (route.fine, "h/2", "h")
        )
        path = coarse_path if route.coarse.fed else route.fine_route_text
        # A gap on the route that both grids join is not what makes the difference.
        opened = (
            []
            if joined_on_other is None
            else [gap.gap_m for gap in fed.gaps if gap.bodies not in joined_on_other]
        )
        if opened:
            return RuleWarning(
                code=WarningCode.OUT_OF_RANGE,
                quantity=FEEDING_GAP_ON_ONE_GRID_QUANTITY,
                value=max(opened),
                message=(
                    f"zone {zone} is fed at {grid} (route {path}) but unfed at {other}: the route "
                    "leads across a gap between two separate bodies that the voxel grid joins at "
                    f"{grid} and keeps apart at {other}; if they form one casting, merge them in "
                    "CAD and repeat the analysis; if the gap is meant, give the zone a riser of "
                    "its own"
                ),
            )
        return RuleWarning(
            code=WarningCode.OUT_OF_RANGE,
            quantity=FEEDING_FED_ON_ONE_GRID_QUANTITY,
            value=fed.max_deficit_m,
            message=(
                f"zone {zone} is fed at {grid} (route {path}, largest deficit "
                f"{fed.max_deficit_m * 1e3:.2f} mm) but unfed at {other}: give the zone a riser of "
                "its own"
            ),
        )
    assert route.deficit_change_m is not None  # fed on both grids
    assert route.limit_m is not None  # without a limit it is unchecked
    coarse_past = fine_past = ""
    if route.same_route:
        beyond = "the grid error explains"
    elif route.deficit_change_m > 0.0:
        beyond = "the grid at h allows for its route"
        fine_past = _past_hot_spot(route.fine, route._fine_zone_texts)
    else:
        beyond = "the grid at h/2 allows for its route"
        coarse_past = _past_hot_spot(route.coarse, [str(zone) for zone in route.coarse.zones])
    cause = "" if route.cause is None else f"; {route.cause}"
    across = [on for on, of in (("h", route.coarse), ("h/2", route.fine)) if of.gaps]
    advice = (
        f"the route at {' and at '.join(across)} leads across a gap between two separate bodies "
        "that the voxel grid joined, and padding does not close a gap: if they form one casting, "
        "merge them in CAD and repeat the analysis; if the gap is meant, give the zone a riser of "
        "its own"
        if across
        else "plan for at least the larger deficit, or check on a finer grid"
    )
    message = (
        f"zone {zone}: largest deficit {route.coarse.max_deficit_m * 1e3:.2f} mm at h (route "
        f"{coarse_path}{coarse_past}) but {route.fine.max_deficit_m * 1e3:.2f} mm at h/2 (route "
        f"{route.fine_route_text}{fine_past}), more than {beyond}{cause}: {advice}"
    )
    change_m = abs(route.deficit_change_m)
    allowed = ValidityRange(min=0.0, max=route.limit_m, unit="m")
    if across:
        return RuleWarning(
            code=WarningCode.OUT_OF_RANGE,
            quantity=FEEDING_DEFICIT_CHANGE_ACROSS_GAP_QUANTITY,
            value=change_m,
            valid_range=allowed,
            message=message,
        )
    return RuleWarning(
        code=WarningCode.OUT_OF_RANGE,
        quantity=FEEDING_DEFICIT_CHANGE_QUANTITY,
        value=change_m,
        valid_range=allowed,
        message=message,
    )


def _change_limit_m(larger: FeedingRoute, smaller: FeedingRoute, same_route: bool) -> float | None:
    """The deficit limit between these two routes without the rounding error (module docstring);
    ``None`` without bounds."""
    larger_range_m = _deficit_range_m(larger)
    if larger_range_m is None or smaller.max_deficit_error_m is None:
        return None
    down_m = larger.max_deficit_m - larger_range_m[0] if same_route else 0.0
    return smaller.max_deficit_error_m + down_m


def _compare_route(
    coarse: FeedingAnalysis,
    fine: FeedingAnalysis,
    coarse_route: FeedingRoute,
    fine_route: FeedingRoute,
    to_fine: dict[int, int],
) -> RouteComparison:
    to_coarse = {b: a for a, b in to_fine.items()}
    route = RouteComparison(
        coarse=coarse_route,
        fine=fine_route,
        fine_zones=tuple(to_coarse.get(zone) for zone in fine_route.zones),
        limit_m=None,
    )
    if route.deficit_change_m is None:  # unfed on a grid
        unfed_on = fine if coarse_route.fed else coarse
        return replace(route, warning=_route_warning(route, unfed_on.joined_bodies))
    rounding_m = _rounding_m(coarse.analysis, coarse_route) + _rounding_m(fine.analysis, fine_route)
    falls = _change_limit_m(coarse_route, fine_route, route.same_route)
    rises = _change_limit_m(fine_route, coarse_route, route.same_route)
    if falls is not None and rises is not None:
        # A deficit is the difference of two radii, each with the rounding of the coordinates.
        fields = coarse.analysis.field, fine.analysis.field
        undirected_m = rounding_m + 2.0 * sum(map(coordinate_rounding_m, fields))
        if abs(route.deficit_change_m) <= undirected_m:
            limit_m = min(falls, rises)
        else:
            limit_m = rises if route.deficit_change_m > 0.0 else falls
        route = replace(route, limit_m=limit_m + rounding_m)
    if route.agrees is False and not route.same_route:
        route = replace(route, change=_change(coarse.analysis, fine.analysis, route, to_fine))
    return replace(route, warning=_route_warning(route))


def _same_zones(a: HotSpotAnalysis, b: HotSpotAnalysis) -> bool:
    """Whether the labels of the two analyses name the same zones: every hot spot of ``a`` lies in
    the zone of ``b`` with its label. The voxel of a hot spot can differ between two fields."""
    return a is b or (
        a.zones.shape == b.zones.shape
        and len(a.hot_spots) == len(b.hot_spots)
        and all(b.zones[spot.index] == spot.zone for spot in a.hot_spots)
    )


def compare_feeding_routes(
    routes: FeedingAnalysis, comparison: HotSpotComparison
) -> FeedingRouteComparison:
    """Compare the feeding routes at h with those at h/2 (module docstring).

    Args:
        routes: The routes at h (:func:`~mrfoundry.analysis.feeding.feeding_routes`). Its riser
            zones are used at h/2 as well, through the matched hot spots.
        comparison: The hot spots at h and h/2
            (:func:`~mrfoundry.analysis.hot_spot_convergence.compare_hot_spots`). When
            ``routes`` was found on another field with the same hot spots (an analysis stored by an
            older version), its routes are found again on ``comparison.coarse``.
    """
    risers = routes.riser_zones
    unmatched_fine = tuple(spot.zone for spot in comparison.unmatched_fine)
    to_fine = {match.coarse_zone: match.fine_zone for match in comparison.matches}
    lost = [zone for zone in risers if zone not in to_fine]
    not_compared: str | None = None
    same_zones = _same_zones(routes.analysis, comparison.coarse)
    unmatched = tuple(
        spot.zone
        for spot in comparison.coarse.hot_spots
        # The labels of the risers mean nothing among other zones.
        if spot.zone not in to_fine and not (same_zones and spot.zone in risers)
    )
    if not same_zones:
        not_compared = "the convergence check finds other hot spots at h than the analysis"
    elif lost:
        names = f"zone {lost[0]}" if len(lost) == 1 else "zones " + ", ".join(map(str, lost))
        not_compared = f"the hot spot of riser {names} has no counterpart at h/2"
    if not_compared is not None:
        count = len(routes.routes)
        warning = RuleWarning(
            code=WarningCode.OUT_OF_RANGE,
            quantity=FEEDING_ROUTES_UNCHECKED_QUANTITY,
            value=float(count),
            message=(
                f"the feeding routes at h (zones: {count}) were not compared with those at h/2: "
                f"{not_compared}"
            ),
        )
        return FeedingRouteComparison(
            riser_zones=risers,
            fine=None,
            routes=(),
            unmatched_zones=unmatched,
            unmatched_fine_zones=unmatched_fine,
            not_compared=not_compared,
            warnings=(warning,) if count else (),
        )
    coarse = (
        routes
        if routes.analysis is comparison.coarse
        else feeding_routes(comparison.coarse, risers)
    )
    fine = feeding_routes(comparison.fine, [to_fine[zone] for zone in risers])
    fine_routes = {route.zone: route for route in fine.routes}
    compared = tuple(
        _compare_route(coarse, fine, route, fine_routes[to_fine[route.zone]], to_fine)
        for route in coarse.routes
        if route.zone in to_fine
    )
    warnings = [route.warning for route in compared if route.warning is not None]
    unchecked = sum(route.agrees is None for route in compared)
    if unchecked:
        warnings.append(
            RuleWarning(
                code=WarningCode.OUT_OF_RANGE,
                quantity=FEEDING_ROUTES_UNCHECKED_QUANTITY,
                value=float(unchecked),
                message=(
                    f"the change of the largest deficit from h to h/2 was not checked (zones: "
                    f"{unchecked}): on at least one grid the distances were not measured to the "
                    "surface of the casting, so the grid error of the deficit is not known"
                ),
            )
        )
    return FeedingRouteComparison(
        riser_zones=risers,
        fine=fine,
        routes=compared,
        unmatched_zones=unmatched,
        unmatched_fine_zones=unmatched_fine,
        warnings=tuple(warnings),
    )
