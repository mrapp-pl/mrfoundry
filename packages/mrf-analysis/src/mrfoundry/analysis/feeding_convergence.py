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

* **The zone is fed on one grid only.** This is always a difference.
* **The largest deficit** of the route. Each grid allows a range for the true value. With ``r`` the
  radius of the hot spot behind a neck, ``k`` the neck radius and ``g`` the voxel diagonal, the true
  hot spot radius is not below ``r`` and at most ``g / 2`` above it, and the true neck radius is at
  most ``g / 2`` above ``k`` (``neck_radius_uncertainty_above_m``) and at most
  ``neck_radius_uncertainty_m`` below it (:mod:`.feeding`, step 5). So the true largest deficit lies
  between the largest ``r - k - g / 2`` (or 0) and the largest ``r - k`` plus ``deficit_error_m`` of
  the necks. The two grids agree when their ranges share a value. The **deficit limit** is the
  change with which they still do: the way from the larger deficit down to the lower end of its
  range, plus the way from the smaller one up to the upper end of its own, plus the rounding error
  of the radii. A larger change cannot come from the grid error on one and the same route.
* **The route itself**, that is its zones and the riser zone it ends at, is reported, but a change
  is no difference by itself. Where zones meet around a point, the position of the grid decides
  which of them touch, and a route can gain or lose a zone without a change of the padding that is
  needed.

**Why the deficit changed.** When it differs and the route changed, the warning names the cause if
the grids show it:

* *Two ways of nearly equal width.* The ways of the two routes are measured on one grid, at h/2 if
  both exist there, otherwise at h. A ball that stays in the zones of a way whose narrowest neck has
  the radius ``b`` can have a radius from ``sqrt(b^2 - g^2 / 4)`` (0 for ``b <= g / 2``) to
  ``b + g / 2`` (:mod:`.hot_spots`, "Neck radius"; the bounds hold for the zones of one way as for
  all of them). When the two ranges share a value, the grid cannot tell which way is wider.
* *Zones that touch on one grid only.* Neither grid has both ways, so their widths cannot be
  compared. The warning names the zones.

Not checked
-----------

The routes are not compared at all when a riser zone has no match at h/2, also when other riser
zones have one: without it the routes at h/2 would answer another question. The same holds when the
routes at h come from zones other than those of the comparison (an analysis stored by an older
version). On the field of a bare grid the deficit has no range, so only "fed on one grid only" is
checked. In all these cases one warning gives the number of zones whose deficit was not checked. A
zone without a match has a warning of its own in the comparison of the hot spots; it is listed
(:attr:`FeedingRouteComparison.unmatched_zones`), not compared.

A zone that agrees can still have a second way of nearly equal width that neither grid chose.

All quantities are SI. Nothing here is a physical constant.
"""

from __future__ import annotations

import itertools
import math
from dataclasses import dataclass, replace
from typing import Any, Final

from mrfoundry.analysis._provenance import warning_provenance
from mrfoundry.analysis.feeding import FeedingAnalysis, FeedingRoute, feeding_routes
from mrfoundry.analysis.hot_spot_convergence import HotSpotComparison
from mrfoundry.analysis.hot_spots import HotSpotAnalysis, _neck_uncertainties_m
from mrfoundry.core.limit_text import outside_limit_texts
from mrfoundry.core.validity import RuleWarning, ValidityRange, WarningCode

__all__ = [
    "FEEDING_CONVERGENCE_METHOD",
    "FEEDING_CONVERGENCE_VERSION",
    "FEEDING_DEFICIT_CHANGE_QUANTITY",
    "FEEDING_FED_ON_ONE_GRID_QUANTITY",
    "FEEDING_ROUTES_UNCHECKED_QUANTITY",
    "FeedingRouteComparison",
    "RouteComparison",
    "compare_feeding_routes",
]

FEEDING_CONVERGENCE_METHOD: Final = "mrfoundry.analysis.feeding_convergence.compare_feeding_routes"
"""Name of the comparison recorded in the provenance."""

FEEDING_CONVERGENCE_VERSION: Final = "1"
"""Version of the comparison. Bump it whenever the same two analyses and risers would give a
different verdict or other warnings."""

FEEDING_DEFICIT_CHANGE_QUANTITY: Final = "feeding_deficit_change"
"""Quantity name of the warning about a zone whose largest deficit changes by more than its limit
(the size of the change in meters, valid up to the limit)."""

FEEDING_FED_ON_ONE_GRID_QUANTITY: Final = "feeding_fed_on_one_grid"
"""Quantity name of the warning about a zone that is fed on one grid only; its value is the largest
deficit of the zone on that grid, in meters."""

FEEDING_ROUTES_UNCHECKED_QUANTITY: Final = "feeding_routes_unchecked"
"""Quantity name of the one warning about zones whose deficit was not checked; its value is their
number."""


@dataclass(frozen=True)
class RouteComparison:
    """The routes of one zone at h and h/2.

    Attributes:
        coarse: The route at h.
        fine: The route of the matched zone at h/2.
        fine_zones: The zones of ``fine`` in the labels at h; ``None`` for a zone without a match.
        coarse_range_m: Lowest and highest true largest deficit that the grid at h allows;
            ``None`` when unfed or on the field of a bare grid.
        fine_range_m: The same for the grid at h/2.
        limit_m: The largest change of the deficit with which both grids can be right; ``None``
            without both ranges.
        equal_ways: Whether a grid that has the ways of both routes cannot tell which is wider
            (module docstring); ``None`` when the route is the same or no grid tells.
        one_grid_contacts: The pairs of zones on the two routes that touch on one grid only, in the
            labels at h, each with the grid (``"h"`` or ``"h/2"``).
        warning: The warning (rule 11) when the grids disagree, otherwise ``None``.
    """

    coarse: FeedingRoute
    fine: FeedingRoute
    fine_zones: tuple[int | None, ...]
    coarse_range_m: tuple[float, float] | None
    fine_range_m: tuple[float, float] | None
    limit_m: float | None
    equal_ways: bool | None = None
    one_grid_contacts: tuple[tuple[int, int, str], ...] = ()
    warning: RuleWarning | None = None

    @property
    def same_route(self) -> bool:
        """Whether both routes go through the same matched zones, in the same order."""
        return self.fine_zones == self.coarse.zones and self.coarse.fed == self.fine.fed

    @property
    def fine_route_text(self) -> str:
        """The route at h/2 in the zone labels at h; a zone without a match in its own label."""
        return " -> ".join(
            f"[{fine} at h/2]" if zone is None else str(zone)
            for zone, fine in zip(self.fine_zones, self.fine.zones, strict=True)
        )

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
        ranges = {"coarse": self.coarse_range_m, "fine": self.fine_range_m}
        return {
            "zone": {"coarse": self.coarse.zone, "fine": self.fine.zone},
            "zones": {"coarse": list(self.coarse.zones), "fine": list(self.fine.zones)},
            "fed": {"coarse": self.coarse.fed, "fine": self.fine.fed},
            "same_route": self.same_route,
            "max_deficit_m": {
                "coarse": self.coarse.max_deficit_m if self.coarse.fed else None,
                "fine": self.fine.max_deficit_m if self.fine.fed else None,
            },
            "max_deficit_range_m": {
                grid: None if ends is None else list(ends) for grid, ends in ranges.items()
            },
            "deficit_change_m": self.deficit_change_m,
            "limit_m": self.limit_m,
            "equal_ways": self.equal_ways,
            "one_grid_contacts": [list(contact) for contact in self.one_grid_contacts],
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
        unmatched_zones: The zones without a riser at h that have no match at h/2.
        not_compared: Why no route was compared, or ``None``.
        warnings: Warnings (rule 11): one per zone on which the grids disagree, then the number of
            zones whose deficit was not checked.
    """

    riser_zones: tuple[int, ...]
    fine: FeedingAnalysis | None
    routes: tuple[RouteComparison, ...]
    unmatched_zones: tuple[int, ...]
    not_compared: str | None = None
    warnings: tuple[RuleWarning, ...] = ()

    @property
    def agrees(self) -> bool | None:
        """``False`` when the grids disagree on a zone; otherwise ``None`` when a zone was not
        checked or has no match, and ``True`` when all agree."""
        verdicts = [route.agrees for route in self.routes]
        if False in verdicts:
            return False
        if self.not_compared is not None or self.unmatched_zones or None in verdicts:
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
            "unmatched_zones": list(self.unmatched_zones),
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


def _neck_radii_m(analysis: HotSpotAnalysis) -> dict[tuple[int, int] | None, float]:
    return {(c.zone_a, c.zone_b): c.neck_radius_m for c in analysis.connections}


def _pairs(way: tuple[int | None, ...]) -> list[tuple[int, int] | None]:
    """The zones joined by each neck of a way, the smaller label first; ``None`` where one of them
    has no label."""
    return [
        None if a is None or b is None else (min(a, b), max(a, b))
        for a, b in itertools.pairwise(way)
    ]


def _equal_ways(
    analysis: HotSpotAnalysis, way: tuple[int | None, ...], route: FeedingRoute
) -> bool | None:
    """Whether ``analysis`` cannot tell ``way`` from ``route`` by their narrowest necks (module
    docstring); ``None`` when it does not have that way or its field has no bounds."""
    radii = _neck_radii_m(analysis)
    narrowest_m = math.inf
    for pair in _pairs(way):
        if pair not in radii:
            return None
        narrowest_m = min(narrowest_m, radii[pair])
    widest_m = route.bottleneck_radius_m
    assert widest_m is not None  # called for a fed zone only
    _, above_m = _neck_uncertainties_m(analysis.field, narrowest_m, narrowest_m)
    below_m, _ = _neck_uncertainties_m(analysis.field, widest_m, widest_m)
    if above_m is None or below_m is None:
        return None
    return narrowest_m + above_m >= widest_m - below_m


def _route_warning(route: RouteComparison) -> RuleWarning | None:
    if route.agrees is not False:
        return None
    zone = route.coarse.zone
    coarse_path = " -> ".join(map(str, route.coarse.zones))
    if route.coarse.fed != route.fine.fed:
        fed, grid, other = (
            (route.coarse, "h", "h/2") if route.coarse.fed else (route.fine, "h/2", "h")
        )
        path = coarse_path if route.coarse.fed else route.fine_route_text
        return RuleWarning(
            code=WarningCode.OUT_OF_RANGE,
            quantity=FEEDING_FED_ON_ONE_GRID_QUANTITY,
            value=fed.max_deficit_m,
            message=(
                f"zone {zone} is fed at {grid} (route {path}, largest deficit "
                f"{fed.max_deficit_m * 1e3:.2f} mm) but unfed at {other}: whether metal joins it "
                "to a riser depends on the grid; give the zone its own riser, or check on a finer "
                "grid"
            ),
        )
    assert route.deficit_change_m is not None  # fed on both grids
    assert route.limit_m is not None  # without a limit it is unchecked
    change_m = abs(route.deficit_change_m)
    change_text, limit_text = outside_limit_texts(
        change_m * 1e3, route.limit_m * 1e3, side="above", value_spec=".2f", limit_spec=".2f"
    )
    message = (
        f"the largest deficit of zone {zone} is {route.coarse.max_deficit_m * 1e3:.2f} mm at h "
        f"(route {coarse_path}) but {route.fine.max_deficit_m * 1e3:.2f} mm at h/2 (route "
        f"{route.fine_route_text}): the change of {change_text} mm is beyond the {limit_text} mm "
        "that the two voxel sizes allow"
    )
    if route.equal_ways:
        message += "; the two ways are nearly equally wide: the grid cannot tell which is wider"
    elif route.one_grid_contacts:
        contacts = ", ".join(f"{a} and {b} only at {on}" for a, b, on in route.one_grid_contacts)
        message += f"; the routes differ because of zones that touch on one grid only: {contacts}"
    message += "; plan for the larger deficit, or check on a finer grid"
    return RuleWarning(
        code=WarningCode.OUT_OF_RANGE,
        quantity=FEEDING_DEFICIT_CHANGE_QUANTITY,
        value=change_m,
        valid_range=ValidityRange(min=0.0, max=route.limit_m, unit="m"),
        message=message,
    )


def _compare_route(
    coarse: FeedingAnalysis,
    fine: FeedingAnalysis,
    coarse_route: FeedingRoute,
    fine_route: FeedingRoute,
    to_fine: dict[int, int],
) -> RouteComparison:
    to_coarse = {b: a for a, b in to_fine.items()}
    ranges = coarse_range, fine_range = _deficit_range_m(coarse_route), _deficit_range_m(fine_route)
    limit_m: float | None = None
    if coarse_range is not None and fine_range is not None:
        (larger, larger_range), (smaller, smaller_range) = sorted(
            ((coarse_route, coarse_range), (fine_route, fine_range)),
            key=lambda pair: -pair[0].max_deficit_m,
        )
        limit_m = math.fsum(
            (
                larger.max_deficit_m - larger_range[0],
                smaller_range[1] - smaller.max_deficit_m,
                _rounding_m(coarse.analysis, coarse_route),
                _rounding_m(fine.analysis, fine_route),
            )
        )
    route = RouteComparison(
        coarse=coarse_route,
        fine=fine_route,
        fine_zones=tuple(to_coarse.get(zone) for zone in fine_route.zones),
        coarse_range_m=ranges[0],
        fine_range_m=ranges[1],
        limit_m=limit_m,
    )
    if not route.same_route and coarse_route.fed and fine_route.fed:
        coarse_way = tuple(to_fine.get(zone) for zone in coarse_route.zones)
        equal = _equal_ways(fine.analysis, coarse_way, fine_route)
        if equal is None:
            equal = _equal_ways(coarse.analysis, route.fine_zones, coarse_route)
        contacts: list[tuple[int, int, str]] = []
        for way, on, analysis in (
            (coarse_way, "h", fine.analysis),
            (route.fine_zones, "h/2", coarse.analysis),
        ):
            radii = _neck_radii_m(analysis)
            for pair in _pairs(way):
                if pair is not None and pair not in radii:
                    a, b = pair if on == "h/2" else sorted((to_coarse[pair[0]], to_coarse[pair[1]]))
                    contacts.append((a, b, on))
        route = replace(route, equal_ways=equal, one_grid_contacts=tuple(contacts))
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
    to_fine = {match.coarse_zone: match.fine_zone for match in comparison.matches}
    lost = [zone for zone in risers if zone not in to_fine]
    not_compared: str | None = None
    if not _same_zones(routes.analysis, comparison.coarse):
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
            unmatched_zones=(),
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
        unmatched_zones=tuple(r.zone for r in coarse.routes if r.zone not in to_fine),
        warnings=tuple(warnings),
    )
