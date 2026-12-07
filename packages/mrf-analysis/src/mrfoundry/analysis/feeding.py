"""Feeding routes and the Heuvers check on the feeding-zone graph (ADR 0011, follow-up).

:func:`mrfoundry.analysis.hot_spots.find_hot_spots` splits a casting into feeding zones,
one per hot spot, and gives the **neck** between every two zones that touch: the highest
pass of the distance field between them, the radius of the largest sphere that can move
from one zone to the other. This module takes those zones and the zones that carry a riser,
and answers, for every other zone, through which zones and necks the riser can feed it,
and whether that route satisfies the Heuvers criterion.

The method is pure geometry on the zone graph: nothing here is a physical constant or a
number from the literature. The Heuvers criterion (``lit_modulus.md`` in
``mrfoundry-internal``; its computer form via the medial axis in Ransing, Sood and Pao
2005) says that the radii of the inscribed spheres must grow monotonically toward the
riser: a section can only be fed through a section at least as thick as itself.

Method
------

1. **Zone graph.** The zones are the nodes; two touching zones are joined by their neck,
   weighted by its radius ``neck_radius_m``.
2. **Feeding route.** For every zone without a riser, the route to a riser zone that
   maximizes the narrowest neck along the way (the widest path, also called the maximum
   bottleneck path). All the routes are read from one **maximum spanning forest** of the
   zone graph in which the riser zones are joined by a common root: the path in a maximum
   spanning tree between two nodes is a widest path between them. The forest is built by
   Kruskal's algorithm with the necks in the order of decreasing radius, ties by the
   labels of the two zones, so the result is deterministic; among routes with the same
   bottleneck, the one in this forest is reported. Every route ends at the first riser
   zone it reaches, and the routes form a tree: the route of a zone continues with the
   route of the next zone on it. A zone whose connected body has no riser zone is
   **unfed**.
3. **Heuvers check.** Along a route ``z_0, z_1, ..., z_k`` (``z_0`` the fed zone, ``z_k``
   the riser zone), the neck ``n_i`` between ``z_(i-1)`` and ``z_i`` feeds everything
   farther from the riser on the route, ``z_0 ... z_(i-1)``. Its **far peak** is the
   largest inscribed radius among those zones, and its **deficit** is
   ``max(0, r_far_peak - r_neck)``: how much thinner the neck is than the thickest section
   it has to feed. A neck is never thicker than the hot spots of the two zones it joins
   (the pass is a value of the field in both zones), so every zone without a riser has a
   deficit at its first neck: on its own, a hot spot cannot be fed through a neck. The
   deficit says how much padding the neck needs, or that the zone needs a riser of its
   own. The route is also checked for **monotonicity**: a zone farther from the riser
   must not have a larger hot spot than a zone nearer to it.
4. **Neck position.** Every neck on a route is located on the grid: the pair of
   neighboring voxels (26-connected), one in each zone, whose smaller distance value is
   the neck radius. Among several such pairs, the one with the lowest voxel index in the
   zone with the smaller label is taken, then the lowest index in the other zone. The
   position is the midpoint of the two voxel centers.

Tolerance
---------

A deficit or an inversion of the radii is a difference of two values of the distance
field. :func:`find_hot_spots` already decides which differences of field values it treats
as real: a maximum whose prominence is not larger than ``min_prominence_m`` is not a hot
spot. By default that threshold is one voxel diagonal, the bound on how much the distance
field overestimates the true distance (ADR 0011, decision 2). The same threshold is the
tolerance here: a deficit or an inversion not larger than ``analysis.min_prominence_m``
cannot be told from zero on this grid, so it is reported but not flagged. It is recorded in
the provenance.

Warnings (rule 11)
------------------

- An unfed zone (:data:`FEEDING_UNFED_ZONE_QUANTITY`, the inscribed radius of its hot
  spot in meters): its connected body has no riser zone.
- A route that violates the Heuvers criterion (:data:`FEEDING_HEUVERS_DEFICIT_QUANTITY`,
  the largest deficit of its necks in meters, valid range ``[0, tolerance]``): the message
  names the neck and its voxel, and whether a zone farther from the riser is thicker than
  a zone nearer to it.

All quantities are SI.
"""

from __future__ import annotations

import itertools
import operator
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any, Final

import numpy as np
from numpy.typing import NDArray

from mrfoundry.analysis.hot_spots import HOT_SPOT_METHOD, HOT_SPOT_METHOD_VERSION, HotSpotAnalysis
from mrfoundry.core.validity import RuleWarning, ValidityRange, WarningCode

__all__ = [
    "FEEDING_HEUVERS_DEFICIT_QUANTITY",
    "FEEDING_METHOD",
    "FEEDING_METHOD_VERSION",
    "FEEDING_UNFED_ZONE_QUANTITY",
    "FeedingAnalysis",
    "FeedingRoute",
    "NeckCheck",
    "feeding_routes",
]

FEEDING_METHOD: Final = "mrfoundry.analysis.feeding.widest_path_heuvers"
"""Name of the feeding-route method recorded in the provenance."""

FEEDING_METHOD_VERSION: Final = "1"
"""Version of the method. Bump it whenever the same hot spot analysis and risers would give
different routes, checks or warnings."""

FEEDING_UNFED_ZONE_QUANTITY: Final = "feeding_unfed_zone"
"""Quantity name of the warning about a zone that no riser zone can reach; its value is the
inscribed radius of the zone's hot spot, in meters."""

FEEDING_HEUVERS_DEFICIT_QUANTITY: Final = "feeding_heuvers_deficit"
"""Quantity name of the warning about a route that violates the Heuvers criterion; its
value is the largest deficit ``r_far_peak - r_neck`` of its necks, in meters."""

_HALF_OFFSETS: Final[tuple[tuple[int, int, int], ...]] = tuple(
    (i, j, k) for i, j, k in itertools.product((-1, 0, 1), repeat=3) if (i, j, k) > (0, 0, 0)
)
"""13 offsets, one of each pair ``o`` and ``-o``, to visit every neighbor pair once."""

_BLOCK_CELLS: Final = 1 << 18
"""Cells of one block of the blockwise search for the neck voxels: a cache size for speed,
not a physical constant. It does not change the result."""


@dataclass(frozen=True)
class NeckCheck:
    """The Heuvers check at one neck of a feeding route.

    Attributes:
        near_zone: The zone on the riser side of the neck.
        far_zone: The zone on the other side, farther from the riser.
        neck_radius_m: Radius of the neck (:attr:`ZoneConnection.neck_radius_m`).
        near_index: Voxel of the neck in ``near_zone``.
        far_index: Voxel of the neck in ``far_zone``; it neighbors ``near_index``.
        position_m: Midpoint of the centers of the two voxels, in meters.
        far_peak_zone: The zone with the largest hot spot on the far side of the neck along
            the route (ties go to the smaller label).
        far_peak_radius_m: Inscribed radius of that hot spot.
        deficit_m: ``max(0, far_peak_radius_m - neck_radius_m)``.
        violated: Whether ``deficit_m`` is larger than the tolerance (module docstring).
    """

    near_zone: int
    far_zone: int
    neck_radius_m: float
    near_index: tuple[int, int, int]
    far_index: tuple[int, int, int]
    position_m: tuple[float, float, float]
    far_peak_zone: int
    far_peak_radius_m: float
    deficit_m: float
    violated: bool

    def to_provenance(self) -> dict[str, Any]:
        """JSON-serializable record of the check."""
        return {
            "near_zone": self.near_zone,
            "far_zone": self.far_zone,
            "neck_radius_m": self.neck_radius_m,
            "near_index": list(self.near_index),
            "far_index": list(self.far_index),
            "position_m": list(self.position_m),
            "far_peak_zone": self.far_peak_zone,
            "far_peak_radius_m": self.far_peak_radius_m,
            "deficit_m": self.deficit_m,
            "violated": self.violated,
        }


@dataclass(frozen=True)
class FeedingRoute:
    """The feeding route of one zone without a riser.

    Attributes:
        zone: The fed zone.
        riser_zone: The riser zone at the end of the route; ``None`` when the zone is unfed.
        zones: The zones of the route from ``zone`` to ``riser_zone``, both included; only
            ``(zone,)`` when unfed.
        necks: The checks at the necks of the route, from ``zone`` toward the riser.
        bottleneck_radius_m: Radius of the narrowest neck of the route; ``None`` when
            unfed.
        max_deficit_m: Largest deficit of the necks (0 when unfed).
        inversion: ``(farther, nearer)``: the pair of zones on the route where a zone
            farther from the riser has the largest excess of inscribed radius over a zone
            nearer to it, beyond the tolerance; ``None`` when the radii grow monotonically
            toward the riser.
        inversion_m: That excess of radius (0 without an inversion).
        warnings: Warnings (rule 11).
    """

    zone: int
    riser_zone: int | None
    zones: tuple[int, ...]
    necks: tuple[NeckCheck, ...]
    bottleneck_radius_m: float | None
    max_deficit_m: float
    inversion: tuple[int, int] | None
    inversion_m: float
    warnings: tuple[RuleWarning, ...] = ()

    @property
    def fed(self) -> bool:
        """Whether a riser zone can be reached from the zone."""
        return self.riser_zone is not None

    @property
    def monotone(self) -> bool:
        """Whether the inscribed radii grow monotonically toward the riser (within the
        tolerance)."""
        return self.inversion is None

    @property
    def violated(self) -> bool:
        """Whether a neck of the route violates the Heuvers criterion."""
        return any(neck.violated for neck in self.necks)

    def to_provenance(self) -> dict[str, Any]:
        """JSON-serializable record of the route."""
        return {
            "zone": self.zone,
            "status": "fed" if self.fed else "unfed",
            "riser_zone": self.riser_zone,
            "zones": list(self.zones),
            "bottleneck_radius_m": self.bottleneck_radius_m,
            "max_deficit_m": self.max_deficit_m,
            "inversion": None if self.inversion is None else list(self.inversion),
            "inversion_m": self.inversion_m,
            "necks": [neck.to_provenance() for neck in self.necks],
        }


@dataclass(frozen=True, eq=False)
class FeedingAnalysis:
    """Feeding routes of all zones without a riser (:func:`feeding_routes`).

    Attributes:
        analysis: The hot spot analysis the routes were found on.
        riser_zones: The zones that carry a riser, sorted.
        routes: One route per zone without a riser, in the order of the zone labels.
        tolerance_m: Tolerance of the deficits and inversions (module docstring).
        warnings: All warnings of the routes (rule 11).
    """

    analysis: HotSpotAnalysis
    riser_zones: tuple[int, ...]
    routes: tuple[FeedingRoute, ...]
    tolerance_m: float
    warnings: tuple[RuleWarning, ...] = ()

    @property
    def has_warnings(self) -> bool:
        """Whether the analysis carries at least one warning."""
        return bool(self.warnings)

    @property
    def unfed_zones(self) -> tuple[int, ...]:
        """The zones that no riser zone can reach."""
        return tuple(route.zone for route in self.routes if not route.fed)

    def route(self, zone: int) -> FeedingRoute | None:
        """The route of ``zone``; ``None`` for a riser zone or a label without a zone."""
        return next((route for route in self.routes if route.zone == zone), None)

    def to_provenance(self) -> dict[str, Any]:
        """JSON-serializable record of the method, the parameters and the results."""
        return {
            "method": FEEDING_METHOD,
            "version": FEEDING_METHOD_VERSION,
            "hot_spot_method": HOT_SPOT_METHOD,
            "hot_spot_method_version": HOT_SPOT_METHOD_VERSION,
            "min_prominence_m": self.analysis.min_prominence_m,
            "tolerance_m": self.tolerance_m,
            "riser_zones": list(self.riser_zones),
            "routes": [route.to_provenance() for route in self.routes],
        }


def _riser_zone_labels(riser_zones: Iterable[int], zone_count: int) -> tuple[int, ...]:
    labels: set[int] = set()
    for zone in riser_zones:
        if isinstance(zone, bool):
            raise TypeError(f"a riser zone must be an integer zone label, got {zone!r}")
        try:
            label = operator.index(zone)
        except TypeError:
            raise TypeError(f"a riser zone must be an integer zone label, got {zone!r}") from None
        if not 1 <= label <= zone_count:
            raise ValueError(
                f"riser zone {label} is not a zone label of the analysis (1 to {zone_count})"
            )
        labels.add(label)
    return tuple(sorted(labels))


def _feeding_forest(
    analysis: HotSpotAnalysis, risers: tuple[int, ...]
) -> tuple[dict[int, int], dict[tuple[int, int], float]]:
    """Parent of every zone reachable from a riser zone in the maximum spanning forest
    (module docstring, step 2), the riser zones pointing to 0, and the neck radius of every
    edge ``(smaller label, larger label)`` of the forest."""
    zone_count = len(analysis.hot_spots)
    root = list(range(zone_count + 1))  # union-find; node 0 joins the riser zones

    def find(i: int) -> int:
        while root[i] != i:
            root[i] = root[root[i]]
            i = root[i]
        return i

    for zone in risers:
        root[find(zone)] = 0
    adjacency: dict[int, list[int]] = {zone: [] for zone in range(1, zone_count + 1)}
    tree: dict[tuple[int, int], float] = {}
    for connection in sorted(
        analysis.connections, key=lambda c: (-c.neck_radius_m, c.zone_a, c.zone_b)
    ):
        a, b = find(connection.zone_a), find(connection.zone_b)
        if a == b:
            continue
        # Keep 0 as the root of the riser component.
        if a == 0:
            root[b] = 0
        else:
            root[a] = b
        adjacency[connection.zone_a].append(connection.zone_b)
        adjacency[connection.zone_b].append(connection.zone_a)
        tree[(connection.zone_a, connection.zone_b)] = connection.neck_radius_m

    parent = dict.fromkeys(risers, 0)
    frontier = list(risers)
    while frontier:
        reached: list[int] = []
        for zone in frontier:
            for other in sorted(adjacency[zone]):
                if other not in parent:
                    parent[other] = zone
                    reached.append(other)
        frontier = reached
    return parent, tree


def _neck_voxels(
    analysis: HotSpotAnalysis, necks: dict[tuple[int, int], float]
) -> dict[tuple[int, int], tuple[int, int]]:
    """For every neck ``(a, b)`` (``a < b``), the flat grid indices of the voxel pair in
    zones ``a`` and ``b`` whose smaller distance is the neck radius (module docstring,
    step 4)."""
    if not necks:
        return {}
    zones = analysis.zones
    values = analysis.field.values_m
    shape = zones.shape
    zone_count = len(analysis.hot_spots) + 1
    wanted_keys = np.array([a * zone_count + b for a, b in necks], dtype=np.int64)
    wanted_values = np.array(list(necks.values()), dtype=np.float64)
    order = np.argsort(wanted_keys)
    wanted_keys, wanted_values = wanted_keys[order], wanted_values[order]
    best: dict[tuple[int, int], tuple[int, int]] = {}
    rows = max(1, _BLOCK_CELLS // (shape[1] * shape[2]))

    def span(delta: int, size: int, low: int = 0, high: int | None = None) -> tuple[int, int]:
        """Range ``[start, stop)`` of the voxels in ``[low, high)`` along one axis whose
        neighbor at ``delta`` lies inside the grid."""
        high = size if high is None else high
        start, stop = max(low, -delta), min(high, size - delta)
        return start, max(start, stop)

    for i0 in range(0, shape[0], rows):
        i1 = min(shape[0], i0 + rows)
        for offset in _HALF_OFFSETS:
            bounds = [
                span(offset[0], shape[0], i0, i1),
                span(offset[1], shape[1]),
                span(offset[2], shape[2]),
            ]
            here_slices = tuple(slice(lo, hi) for lo, hi in bounds)
            there_slices = tuple(
                slice(lo + d, hi + d) for (lo, hi), d in zip(bounds, offset, strict=True)
            )
            here, there = zones[here_slices], zones[there_slices]
            cross = (here > 0) & (there > 0) & (here != there)
            if not cross.any():
                continue
            local = np.nonzero(cross)
            za, zb = here[local].astype(np.int64), there[local].astype(np.int64)
            key = np.minimum(za, zb) * zone_count + np.maximum(za, zb)
            slot = np.clip(np.searchsorted(wanted_keys, key), 0, wanted_keys.size - 1)
            value = np.minimum(values[here_slices][local], values[there_slices][local])
            hit = (wanted_keys[slot] == key) & (value == wanted_values[slot])
            if not hit.any():
                continue
            here_coords = tuple(c[hit] + lo for c, (lo, _) in zip(local, bounds, strict=True))
            there_coords = tuple(c + d for c, d in zip(here_coords, offset, strict=True))
            fa = np.ravel_multi_index(here_coords, shape)
            fb = np.ravel_multi_index(there_coords, shape)
            swap = za[hit] > zb[hit]
            first = np.where(swap, fb, fa)  # the voxel in the zone with the smaller label
            second = np.where(swap, fa, fb)
            for k, f, s in zip(key[hit].tolist(), first.tolist(), second.tolist(), strict=True):
                pair = (k // zone_count, k % zone_count)
                if pair not in best or (f, s) < best[pair]:
                    best[pair] = (f, s)
    return best


def _triple(flat_index: int, shape: tuple[int, ...]) -> tuple[int, int, int]:
    i, j, k = np.unravel_index(flat_index, shape)
    return (int(i), int(j), int(k))


def _inversion(
    zones: tuple[int, ...], radius: dict[int, float], tolerance_m: float
) -> tuple[tuple[int, int] | None, float]:
    """The pair ``(farther, nearer)`` of zones of a route with the largest excess of radius
    of the farther one, if it is larger than the tolerance."""
    worst: tuple[int, int] | None = None
    worst_m = 0.0
    farthest = zones[0]  # the largest radius so far, from the start of the route
    for zone in zones[1:]:
        excess = radius[farthest] - radius[zone]
        if excess > tolerance_m and excess > worst_m:
            worst, worst_m = (farthest, zone), excess
        if radius[zone] > radius[farthest]:
            farthest = zone
    return worst, worst_m


def feeding_routes(analysis: HotSpotAnalysis, riser_zones: Iterable[int]) -> FeedingAnalysis:
    """Feeding routes and the Heuvers check for every zone without a riser (module
    docstring).

    Args:
        analysis: Result of :func:`mrfoundry.analysis.hot_spots.find_hot_spots`.
        riser_zones: Labels of the zones that carry a riser (:attr:`HotSpot.zone`). May be
            empty: then every zone is unfed.

    Returns:
        The routes of the zones without a riser, with their Heuvers checks and warnings.

    Raises:
        TypeError: If ``analysis`` is not a :class:`HotSpotAnalysis` or a riser zone is not
            an integer.
        ValueError: If a riser zone is not a zone label of the analysis.
    """
    if not isinstance(analysis, HotSpotAnalysis):
        raise TypeError(f"feeding_routes takes a HotSpotAnalysis, got {type(analysis).__name__}")
    zone_count = len(analysis.hot_spots)
    risers = _riser_zone_labels(riser_zones, zone_count)
    tolerance_m = analysis.min_prominence_m
    radius = {spot.zone: spot.inscribed_radius_m for spot in analysis.hot_spots}
    parent, tree = _feeding_forest(analysis, risers)

    paths: dict[int, tuple[int, ...]] = {}
    for zone in range(1, zone_count + 1):
        if zone in risers or zone not in parent:
            continue
        walk = [zone]
        while walk[-1] not in risers:
            walk.append(parent[walk[-1]])
        paths[zone] = tuple(walk)
    used = {(min(a, b), max(a, b)) for path in paths.values() for a, b in itertools.pairwise(path)}
    voxels = _neck_voxels(analysis, {edge: tree[edge] for edge in sorted(used)})

    grid = analysis.field.grid
    shape = grid.shape
    origin = np.asarray(grid.origin_m, dtype=np.float64)
    spacing = np.asarray(grid.spacing_m, dtype=np.float64)

    def center(index: tuple[int, int, int]) -> NDArray[np.float64]:
        return np.asarray(origin + (np.asarray(index, dtype=np.float64) + 0.5) * spacing)

    routes: list[FeedingRoute] = []
    all_warnings: list[RuleWarning] = []
    for zone in range(1, zone_count + 1):
        if zone in risers:
            continue
        if zone not in paths:
            warning = RuleWarning(
                code=WarningCode.OUT_OF_RANGE,
                quantity=FEEDING_UNFED_ZONE_QUANTITY,
                value=radius[zone],
                message=(
                    f"zone {zone} (hot spot of inscribed radius {radius[zone] * 1e3:.2f} mm) "
                    "is in a body without a riser zone: it is not fed"
                ),
            )
            all_warnings.append(warning)
            routes.append(
                FeedingRoute(
                    zone=zone,
                    riser_zone=None,
                    zones=(zone,),
                    necks=(),
                    bottleneck_radius_m=None,
                    max_deficit_m=0.0,
                    inversion=None,
                    inversion_m=0.0,
                    warnings=(warning,),
                )
            )
            continue
        path = paths[zone]
        checks: list[NeckCheck] = []
        peak_zone = path[0]
        for far, near in itertools.pairwise(path):
            if radius[far] > radius[peak_zone] or (
                radius[far] == radius[peak_zone] and far < peak_zone
            ):
                peak_zone = far
            edge = (min(far, near), max(far, near))
            neck_m = tree[edge]
            first, second = voxels[edge]
            far_flat, near_flat = (first, second) if far < near else (second, first)
            far_index, near_index = _triple(far_flat, shape), _triple(near_flat, shape)
            midpoint = (center(far_index) + center(near_index)) / 2
            deficit_m = max(0.0, radius[peak_zone] - neck_m)
            checks.append(
                NeckCheck(
                    near_zone=near,
                    far_zone=far,
                    neck_radius_m=neck_m,
                    near_index=near_index,
                    far_index=far_index,
                    position_m=(float(midpoint[0]), float(midpoint[1]), float(midpoint[2])),
                    far_peak_zone=peak_zone,
                    far_peak_radius_m=radius[peak_zone],
                    deficit_m=deficit_m,
                    violated=deficit_m > tolerance_m,
                )
            )
        inversion, inversion_m = _inversion(path, radius, tolerance_m)
        max_deficit_m = max(check.deficit_m for check in checks)
        warnings: list[RuleWarning] = []
        violated = [check for check in checks if check.violated]
        if violated:
            worst = max(violated, key=lambda check: check.deficit_m)  # first of equal ones
            x, y, z = (value * 1e3 for value in worst.position_m)
            message = (
                f"zone {zone} is fed from the riser on zone {path[-1]} through "
                f"{len(violated)} neck(s) thinner than the hot spot behind them (Heuvers "
                f"criterion); the worst, between zones {worst.far_zone} and "
                f"{worst.near_zone} at voxel {worst.far_index} ({x:.1f}, {y:.1f}, {z:.1f}) "
                f"mm, has a radius of {worst.neck_radius_m * 1e3:.2f} mm against "
                f"{worst.far_peak_radius_m * 1e3:.2f} mm of hot spot {worst.far_peak_zone}"
            )
            if inversion is not None:
                message += (
                    f"; zone {inversion[0]}, farther from the riser, is thicker than zone "
                    f"{inversion[1]} by {inversion_m * 1e3:.2f} mm"
                )
            message += ": pad the section at the neck or give the zone its own riser"
            warnings.append(
                RuleWarning(
                    code=WarningCode.OUT_OF_RANGE,
                    quantity=FEEDING_HEUVERS_DEFICIT_QUANTITY,
                    value=max_deficit_m,
                    valid_range=ValidityRange(min=0.0, max=tolerance_m, unit="m"),
                    message=message,
                )
            )
        all_warnings.extend(warnings)
        routes.append(
            FeedingRoute(
                zone=zone,
                riser_zone=path[-1],
                zones=path,
                necks=tuple(checks),
                bottleneck_radius_m=min(check.neck_radius_m for check in checks),
                max_deficit_m=max_deficit_m,
                inversion=inversion,
                inversion_m=inversion_m,
                warnings=tuple(warnings),
            )
        )
    return FeedingAnalysis(
        analysis=analysis,
        riser_zones=risers,
        routes=tuple(routes),
        tolerance_m=tolerance_m,
        warnings=tuple(all_warnings),
    )
