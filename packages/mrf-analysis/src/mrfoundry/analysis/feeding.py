"""Feeding routes and the Heuvers check on the feeding-zone graph (ADR 0011, follow-up).

:func:`mrfoundry.analysis.hot_spots.find_hot_spots` splits a casting into feeding zones,
one per hot spot, and gives the **neck** between every two zones that touch: the highest
pass of the distance field between them, the radius of the largest sphere that can move
from one zone to the other. This module takes those zones and the zones that carry a riser,
and answers, for every other zone, through which zones and necks the riser can feed it,
how much thinner than the hot spots behind them those necks are, and whether the hot spots
along the route grow toward the riser.

The method is pure geometry on the zone graph: nothing here is a physical constant or a
number from the literature. The Heuvers criterion (``lit_modulus.md`` in
``mrfoundry-internal``) says that the radii of the inscribed spheres must grow monotonically
toward the riser: a section can only be fed through a section at least as thick as itself.
Its computer form via the medial axis is Ransing, Sood and Pao 2005 (``lit_modulus.md``
ref. 13, read as an abstract only; TODO(source): no BibTeX key in ``docs/theory/refs.bib``
yet). The citation only names the criterion: no number of this module comes from it. ADR
0011 is still proposed (``mrfoundry-internal``, branch ``docs/adr-0011-hot-spots-feeding-
zones``).

Riser position
--------------

A riser is given by its zone, not by its position: a riser zone is assumed to be fed at its
hot spot, so the riser feeds the whole zone and nothing is checked inside it. A casting with
a single zone (a stepped taper without a neck, for example) therefore has no route and no
warning, wherever on it the riser would sit. This assumption is recorded in the provenance
(``riser_position``). A riser that sits away from the hot spot of its zone, for example on
the thin end of a taper, is not checked here.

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
   route of the next zone on it. No neck joins two bodies with mold between them that
   the grid separates (:mod:`.hot_spots`, "Bodies"), so a zone whose body has no riser
   zone is **unfed**.

   The widest path is our own choice: no literature was found for how to choose the route,
   and like the partition into zones (:mod:`.hot_spots`) it needs validation on the T0 and
   T3 castings. It maximizes the narrowest neck, not the deficits (step 3) nor the length
   of the route. A zone may therefore be routed around through several zones to avoid a
   slightly thinner direct neck to a riser zone: on a ring of four blocks with the riser on
   one of them, a neighbor of the riser zone can be routed around the ring through the two
   other blocks rather than through its own thinner neck to the riser zone (a test in
   ``tests/test_feeding.py``).
3. **Heuvers check.** Along a route ``z_0, z_1, ..., z_k`` (``z_0`` the fed zone, ``z_k``
   the riser zone), the neck ``n_i`` between ``z_(i-1)`` and ``z_i`` feeds everything
   farther from the riser on the route, ``z_0 ... z_(i-1)``. Its **far peak** is the
   largest inscribed radius among those zones, and its **deficit** is
   ``max(0, r_far_peak - r_neck)``: how much thinner the neck is than the thickest section
   it has to feed, so how much padding the neck would need to satisfy the criterion.
4. **Monotonicity.** The route is also checked for an **inversion**: a zone farther from
   the riser with a larger hot spot than a zone nearer to it. Padding the necks alone does
   not remove an inversion: the thinner zone nearer to the riser needs padding too.
5. **Grid error of the deficit.** Both radii of a deficit come from voxel centers, and both
   errors can make the deficit too small. On a field measured to the surface each is bounded.
   With ``g`` the voxel diagonal ``|spacing|``, the hot spot radius is low by at most ``g / 2``,
   because some voxel center lies that close to the center of the largest sphere. The true radius
   of a neck of radius ``k`` is smaller by at most ``k - sqrt(k^2 - g^2 / 4)``, and by ``k`` for
   ``k < g / 2`` (:attr:`NeckCheck.neck_radius_uncertainty_m`; derived in :mod:`.hot_spots`, "Neck
   radius"). So the true deficit is larger than the reported one by at most ``g / 2`` plus this
   value (:attr:`NeckCheck.deficit_error_m`). The deficit
   itself is not changed. The field of a bare grid has no such bound (``None``): it can be high
   by more where the solid has narrow gaps ("Threshold" in :mod:`.hot_spots`). The bound holds
   for the necks of the reported route. The grid can also change which route is the widest when
   two routes have necks of nearly the same radius, and the other route can pass a much larger
   hot spot; the bound does not cover that. :mod:`.feeding_convergence` compares the routes of two
   grids.
6. **Neck position.** Every neck on a route is located on the grid: the pair of
   neighboring voxels (26-connected), one in each zone, whose smaller distance value is
   the neck radius. Among several such pairs, the one with the lowest voxel index in the
   zone with the smaller label is taken, then the lowest index in the other zone. The
   position is the midpoint of the two voxel centers.

7. **Gaps between bodies.** The grid can join two separate bodies of the surface mesh that nearly
   touch, such as a riser drawn 0.2 mm above the casting. A route then leads across mold. The gaps
   that a route cannot do without are recorded (:attr:`FeedingRoute.gaps`, :mod:`.body_gaps`). A
   body that only stands beside the route is none, though a neck next to it can read too wide. The
   routes, the radii and the deficits stay the same. For an unfed zone the nearest body that the
   grid kept apart from its own is given (:attr:`FeedingRoute.kept_apart`), and for a fed zone whose
   route crosses no gap the nearest one with a riser that stands at this zone: its riser may be
   drawn already, without touching, and the route then goes a long way round to another. A gap in or
   next to a riser zone that no route and no kept-apart body names is given by
   :attr:`FeedingAnalysis.riser_gaps`: that riser may not touch the casting. The gap to a
   body with nothing but riser zones is given at any width
   (:func:`~mrfoundry.analysis.body_gaps.with_far_risers`). All of this is only known on a field
   with its surface mesh.

Every zone without a riser is an isolated hot spot
--------------------------------------------------

The deficit is not a pass/fail check, because on the zones of :func:`find_hot_spots` it is
always larger than the grid can resolve. Two zones that touch hold two hot spots. The lower
one (either one, if they are equal), of radius ``r_low``, is not the highest maximum of its
body, so it is a hot spot only because its prominence is larger than ``min_prominence_m``.
The zones are flooded in the order of decreasing pass height, so each hot spot reaches the
neck through its own zone without descending below the neck: the neck is a pass from the
lower hot spot to a higher one, and not higher than the pass that defines the prominence.
Hence ``r_low - r_neck >= prominence > min_prominence_m``. The first neck
of every route therefore has a deficit larger than ``min_prominence_m``, whichever of the
two zones is thicker. In the words of ``lit_modulus.md``: every maximum without a
monotonic path to a riser is an **isolated hot spot**, and every zone without a riser of
its own is one. The Heuvers warning (below) is therefore given for every fed zone
whose route crosses no gap between bodies (step 7): it says
that the hot spot needs its own riser, padding of the necks on its route by the deficit, or
a chill. Its value, the largest deficit, is how much padding that would take.

The inversion, by contrast, compares the hot spots of two zones, which can differ by any
amount. On a field measured to the surface each of the two radii is low by at most ``g / 2``
(step 5), so a difference larger than ``g / 2`` has the right sign, apart from rounding,
whatever the threshold ``analysis.min_prominence_m`` is. That is the tolerance there (issue
#2524: with the threshold, twice as large by default, a measured one of 4.94 mm was dropped at
3 mm spacing). The field of a bare grid has no such bound; there the tolerance is the threshold,
which :func:`find_hot_spots` uses to tell two values of the field apart, but at most its default
(:data:`~.hot_spots.DEFAULT_MIN_PROMINENCE_DIAGONALS`), so that a larger one does not widen it. A
difference not larger than the tolerance is no inversion, but it is not hidden: the route records
it (:attr:`FeedingRoute.undecided_inversion`), and the warning names it unless it reads 0.00 mm.
A small inversion that the grid measures as 0 or the other way round is not seen. The tolerance
is recorded in the provenance.

Warnings (rule 11)
------------------

- An unfed zone (:data:`FEEDING_UNFED_ZONE_QUANTITY`, the inscribed radius of its hot
  spot in meters): its body has no riser zone. The message names a body that the grid kept
  apart, if there is one (step 7).
- A route across a gap (:data:`FEEDING_ACROSS_GAP_QUANTITY`, the largest deficit of the necks of
  its route in meters): the grid joined two bodies on it. It takes the place of the next warning:
  where mold lies between the two bodies, padding a neck does not help, and where the two are one
  casting, the analysis has to be repeated on the merged model.
- A gap at a riser zone (:data:`FEEDING_RISER_GAP_QUANTITY`, the gap in meters), when no route
  and no unfed zone names it.
- Each of these names a gap, and so does the next one where a riser does not touch. When the gap is
  no wider than the error of the facets of the model, the modulus takes it for contact
  (:mod:`mrfoundry.mesh.contact_gaps`). The message then says that no metal flows across it all the
  same.
- An isolated hot spot (:data:`FEEDING_HEUVERS_DEFICIT_QUANTITY`, the largest deficit of
  the necks of its route in meters; given whenever that deficit is larger than zero, which
  is every fed zone of a :func:`find_hot_spots` analysis, unless its route crosses a gap): the
  message names the worst neck and its voxel, the inversion, if any (or an undecided one), a riser
  that the grid kept apart, if any, before the advice to pad a neck, and how much larger the
  deficit can be because of the grid (step 5), if that is bounded. Every route keeps its own. When
  several zones have the same worst neck, the list for the casting has one warning for all of them,
  because that neck is what the engineer changes (issue #3204). It names every one of these zones,
  its value is the largest of their deficits, and it says when padding this neck is not enough. A
  zone next to a riser that the grid kept apart stays on its own there, for the advice that only it
  has, and so does one whose route crosses a gap.

The warnings are recorded in the provenance of every route and of the whole analysis, in the
same form as those of :mod:`.hot_spots`.

All quantities are SI.
"""

from __future__ import annotations

import itertools
import math
import operator
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from functools import partial
from typing import Any, Final, NamedTuple

import numpy as np

from mrfoundry.analysis._provenance import warning_provenance
from mrfoundry.analysis.body_gaps import (
    KeptApartBody,
    RiserGap,
    RouteGap,
    body_of_cells,
    find_contacts,
    joined_by_contacts,
    kept_apart_neighbors,
    mesh_bodies,
    riser_gaps,
    route_gaps,
    with_far_risers,
    zone_nearest,
)
from mrfoundry.analysis.edt_field import DistanceReference
from mrfoundry.analysis.hot_spots import (
    DEFAULT_MIN_PROMINENCE_DIAGONALS,
    HOT_SPOT_METHOD,
    HOT_SPOT_METHOD_VERSION,
    HotSpotAnalysis,
    ZoneConnection,
)
from mrfoundry.core.limit_text import outside_limit_texts
from mrfoundry.core.units import format_significant, m_to_mm
from mrfoundry.core.validity import RuleWarning, WarningCode
from mrfoundry.geometry.surface_mesh import contact_gap_m
from mrfoundry.mesh.near_bodies import (
    MAX_LISTED_PAIRS,
    contact_note,
    counts_as_contact,
    near_bodies,
)

__all__ = [
    "FEEDING_ACROSS_GAP_QUANTITY",
    "FEEDING_HEUVERS_DEFICIT_QUANTITY",
    "FEEDING_METHOD",
    "FEEDING_METHOD_VERSION",
    "FEEDING_RISER_GAP_QUANTITY",
    "FEEDING_RISER_POSITION",
    "FEEDING_UNFED_ZONE_QUANTITY",
    "FeedingAnalysis",
    "FeedingRoute",
    "NeckCheck",
    "deficit_error_mm",
    "feeding_routes",
]

FEEDING_METHOD: Final = "mrfoundry.analysis.feeding.widest_path_heuvers"
"""Name of the feeding-route method recorded in the provenance."""

FEEDING_METHOD_VERSION: Final = "7"
"""Version of the method. Bump it whenever the same hot spot analysis and risers would give
different routes, checks or warnings."""

FEEDING_UNFED_ZONE_QUANTITY: Final = "feeding_unfed_zone"
"""Quantity name of the warning about a zone that no riser zone can reach; its value is the
inscribed radius of the zone's hot spot, in meters."""

FEEDING_HEUVERS_DEFICIT_QUANTITY: Final = "feeding_heuvers_deficit"
"""Quantity name of the warning about an isolated hot spot: a fed zone without a riser of its
own, whose route has a neck thinner than the hot spot behind it (Heuvers criterion). Its
value is the largest deficit ``r_far_peak - r_neck`` of the necks of the route, in meters.
Every fed zone of a :func:`find_hot_spots` analysis gets one, unless its route leads across a gap
(module docstring)."""

FEEDING_ACROSS_GAP_QUANTITY: Final = "feeding_across_gap"
"""Quantity name of the warning about a fed zone whose route leads across the gap between two
separate bodies that the voxel grid joined. Its value is the largest deficit of the route, in
meters, as for :data:`FEEDING_HEUVERS_DEFICIT_QUANTITY`, whose place it takes."""

FEEDING_RISER_GAP_QUANTITY: Final = "feeding_riser_gap"
"""Quantity name of the warning about a gap between separate bodies in or next to a riser zone,
which no route and no unfed zone names. Its value is the gap in meters."""

FEEDING_RISER_POSITION: Final = "hot_spot_of_riser_zone"
"""How the position of a riser is modeled, recorded in the provenance: a riser zone is
assumed to be fed at its hot spot (module docstring, "Riser position")."""

_GAP_DIGITS: Final = 3
"""Significant digits of a gap in a message, as in :mod:`mrfoundry.mesh.near_bodies`."""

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
        deficit_m: ``max(0, far_peak_radius_m - neck_radius_m)``: the padding the neck
            would need to satisfy the Heuvers criterion. Larger than
            ``min_prominence_m`` at the first neck of every route (module docstring).
        deficit_error_m: How much larger than ``deficit_m`` the true deficit can be at most,
            because of the voxel grid (module docstring, step 5); ``None`` on the field of a
            bare grid.
        neck_radius_uncertainty_m: How much smaller than ``neck_radius_m`` the true radius can
            be at most (:attr:`ZoneConnection.neck_radius_uncertainty_m`).
        neck_radius_uncertainty_above_m: How much larger it can be at most
            (:attr:`ZoneConnection.neck_radius_uncertainty_above_m`).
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
    deficit_error_m: float | None = None
    neck_radius_uncertainty_m: float | None = None
    neck_radius_uncertainty_above_m: float | None = None

    @property
    def connection_shown(self) -> bool | None:
        """Whether the grid shows that metal connects the two zones here
        (:attr:`ZoneConnection.connection_shown`)."""
        if self.neck_radius_uncertainty_m is None:
            return None
        return self.neck_radius_uncertainty_m < self.neck_radius_m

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
            "deficit_error_m": self.deficit_error_m,
            "neck_radius_uncertainty_m": self.neck_radius_uncertainty_m,
            "neck_radius_uncertainty_above_m": self.neck_radius_uncertainty_above_m,
            "connection_shown": self.connection_shown,
        }


@dataclass(frozen=True)
class FeedingRoute:
    """The feeding route of one zone without a riser.

    Attributes:
        zone: The fed zone.
        riser_zone: The riser zone at the end of the route; ``None`` when the zone is unfed.
        zones: The zones of the route from ``zone`` to ``riser_zone``, both included; only
            ``(zone,)`` when unfed.
        necks: The checks at the necks of the route, from ``zone`` toward the riser. The
            routes through a neck that see the same far peak share one check (the checks
            are immutable), so the necks are located once however many routes pass them.
        bottleneck_radius_m: Radius of the narrowest neck of the route; ``None`` when
            unfed.
        max_deficit_m: Largest deficit of the necks (0 when unfed): the padding the route
            would need to satisfy the Heuvers criterion.
        max_deficit_error_m: How much larger than ``max_deficit_m`` the true largest deficit
            on this route can be at most, because of the voxel grid (module docstring, step 5);
            ``None`` when unfed or on the field of a bare grid.
        inversion: ``(farther, nearer)``: the pair of zones on the route where a zone
            farther from the riser has the largest excess of inscribed radius over a zone
            nearer to it, beyond the inversion tolerance; ``None`` when there is none.
        inversion_m: That excess of radius (0 without an inversion).
        warnings: Warnings (rule 11).
        undecided_inversion: The same pair when its excess is above 0 but not beyond the
            tolerance, so that the grid cannot tell which hot spot is larger; ``None``
            otherwise.
        undecided_inversion_m: That excess of radius (0 without such a pair).
        gaps: The gaps between separate bodies that the voxel grid joined on this route, from
            ``zone`` toward the riser (module docstring, step 7); empty when there is none or
            when no mesh tells.
        kept_apart: The nearest body that the voxel grid kept apart from that of the zone (module
            docstring, step 7). For an unfed zone, one with a riser zone first; for a fed zone,
            only one with a riser zone that stands at this zone, and only when ``gaps`` is empty.
            ``None`` when there is none or when no mesh tells.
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
    max_deficit_error_m: float | None = None
    undecided_inversion: tuple[int, int] | None = None
    undecided_inversion_m: float = 0.0
    gaps: tuple[RouteGap, ...] = ()
    kept_apart: KeptApartBody | None = None

    @property
    def fed(self) -> bool:
        """Whether a riser zone can be reached from the zone."""
        return self.riser_zone is not None

    @property
    def bottleneck(self) -> NeckCheck | None:
        """The check at the narrowest neck, the first of equal ones; ``None`` when unfed. Its
        two uncertainties are those of :attr:`bottleneck_radius_m` as well: both limits of a
        neck on a route grow with its radius, so the narrowest neck has the lowest ones."""
        return min(self.necks, key=lambda neck: neck.neck_radius_m, default=None)

    @property
    def monotone(self) -> bool:
        """Whether the hot spots of the route grow monotonically toward the riser (within
        the inversion tolerance). The necks never do (module docstring)."""
        return self.inversion is None

    def to_provenance(self) -> dict[str, Any]:
        """JSON-serializable record of the route and its warnings."""
        narrowest = self.bottleneck
        return {
            "zone": self.zone,
            "status": "fed" if self.fed else "unfed",
            "riser_zone": self.riser_zone,
            "zones": list(self.zones),
            "bottleneck_radius_m": self.bottleneck_radius_m,
            "bottleneck_radius_uncertainty_m": (
                None if narrowest is None else narrowest.neck_radius_uncertainty_m
            ),
            "bottleneck_radius_uncertainty_above_m": (
                None if narrowest is None else narrowest.neck_radius_uncertainty_above_m
            ),
            "max_deficit_m": self.max_deficit_m,
            "max_deficit_error_m": self.max_deficit_error_m,
            "inversion": None if self.inversion is None else list(self.inversion),
            "inversion_m": self.inversion_m,
            "undecided_inversion": (
                None if self.undecided_inversion is None else list(self.undecided_inversion)
            ),
            "undecided_inversion_m": self.undecided_inversion_m,
            "gaps": [gap.to_provenance() for gap in self.gaps],
            "kept_apart": None if self.kept_apart is None else self.kept_apart.to_provenance(),
            "necks": [neck.to_provenance() for neck in self.necks],
            "warnings": [warning_provenance(w) for w in self.warnings],
        }


@dataclass(frozen=True, eq=False)
class FeedingAnalysis:
    """Feeding routes of all zones without a riser (:func:`feeding_routes`).

    Attributes:
        analysis: The hot spot analysis the routes were found on.
        riser_zones: The zones that carry a riser, sorted. Each is assumed to be fed at
            its hot spot (:data:`FEEDING_RISER_POSITION`).
        routes: One route per zone without a riser, in the order of the zone labels.
        inversion_tolerance_m: A difference of the hot spot radii not larger than this is
            undecided, not an inversion: half a voxel diagonal, or on the field of a bare grid
            ``analysis.min_prominence_m``, at most its default (module docstring).
        warnings: The warnings of the routes, with one for all isolated hot spots that have the
            same worst neck (module docstring), then those of the riser zones (rule 11).
        riser_gaps: Gaps between separate bodies at riser zones that no route names (module
            docstring, step 7).
        joined_bodies: The pairs of separate bodies of the mesh that the grid joined, by the labels
            of :attr:`~mrfoundry.analysis.body_gaps.RouteGap.bodies`; ``None`` when no mesh with
            more than one body tells them apart.
    """

    analysis: HotSpotAnalysis
    riser_zones: tuple[int, ...]
    routes: tuple[FeedingRoute, ...]
    inversion_tolerance_m: float
    warnings: tuple[RuleWarning, ...] = ()
    riser_gaps: tuple[RiserGap, ...] = ()
    joined_bodies: frozenset[tuple[int, int]] | None = None

    @property
    def has_warnings(self) -> bool:
        """Whether the analysis carries at least one warning."""
        return bool(self.warnings)

    @property
    def contact_gap_m(self) -> float:
        """Width up to which the modulus takes a gap between two bodies for contact, 0 when it takes
        none (:func:`~mrfoundry.geometry.surface_mesh.contact_gap_m`)."""
        return _contact_gap_m(self.analysis)

    @property
    def unfed_zones(self) -> tuple[int, ...]:
        """The zones that no riser zone can reach."""
        return tuple(route.zone for route in self.routes if not route.fed)

    def route(self, zone: int) -> FeedingRoute | None:
        """The route of ``zone``; ``None`` for a riser zone or a label without a zone."""
        return next((route for route in self.routes if route.zone == zone), None)

    def to_provenance(self) -> dict[str, Any]:
        """JSON-serializable record of the method, the parameters, the results and the
        warnings."""
        return {
            "method": FEEDING_METHOD,
            "version": FEEDING_METHOD_VERSION,
            "hot_spot_method": HOT_SPOT_METHOD,
            "hot_spot_method_version": HOT_SPOT_METHOD_VERSION,
            "min_prominence_m": self.analysis.min_prominence_m,
            "inversion_tolerance_m": self.inversion_tolerance_m,
            "riser_zones": list(self.riser_zones),
            "riser_position": FEEDING_RISER_POSITION,
            "routes": [route.to_provenance() for route in self.routes],
            "riser_gaps": [gap.to_provenance() for gap in self.riser_gaps],
            "warnings": [warning_provenance(w) for w in self.warnings],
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
    step 6)."""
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


def _check_finite(analysis: HotSpotAnalysis) -> None:
    """Raise ``ValueError`` for a non-finite radius or threshold: a NaN radius would give a
    deficit of 0 and no warning (``max(0, nan)`` is 0)."""
    values = [("the hot spot threshold", analysis.min_prominence_m)]
    values += [
        (f"the inscribed radius of zone {s.zone}", s.inscribed_radius_m) for s in analysis.hot_spots
    ]
    values += [
        (f"the neck radius between zones {c.zone_a} and {c.zone_b}", c.neck_radius_m)
        for c in analysis.connections
    ]
    for name, value in values:
        if not math.isfinite(value):
            raise ValueError(f"{name} must be finite, got {value!r}")


class _NeckGeometry(NamedTuple):
    """The part of a :class:`NeckCheck` that depends only on the neck, not on the route."""

    radius_m: float
    near_index: tuple[int, int, int]
    far_index: tuple[int, int, int]
    position_m: tuple[float, float, float]


def _neck_geometry(
    analysis: HotSpotAnalysis,
    parent: dict[int, int],
    tree: dict[tuple[int, int], float],
    voxels: dict[tuple[int, int], tuple[int, int]],
    far_zones: list[int],
) -> dict[int, _NeckGeometry]:
    """For every zone of ``far_zones``, the neck to its parent on the feeding routes with its
    voxels and position (module docstring, step 6). Every neck is located once, however many
    routes pass it."""
    if not far_zones:
        return {}
    far_flat: list[int] = []
    near_flat: list[int] = []
    for far in far_zones:
        near = parent[far]
        first, second = voxels[(min(far, near), max(far, near))]  # smaller label first
        far_flat.append(first if far < near else second)
        near_flat.append(second if far < near else first)
    grid = analysis.field.grid
    origin = np.asarray(grid.origin_m, dtype=np.float64)
    spacing = np.asarray(grid.spacing_m, dtype=np.float64)
    far_index = np.stack(np.unravel_index(np.array(far_flat, dtype=np.int64), grid.shape), axis=1)
    near_index = np.stack(np.unravel_index(np.array(near_flat, dtype=np.int64), grid.shape), axis=1)
    far_center = origin + (far_index.astype(np.float64) + 0.5) * spacing
    near_center = origin + (near_index.astype(np.float64) + 0.5) * spacing
    position = (far_center + near_center) / 2
    geometry: dict[int, _NeckGeometry] = {}
    for far, far_row, near_row, position_row in zip(
        far_zones, far_index.tolist(), near_index.tolist(), position.tolist(), strict=True
    ):
        near = parent[far]
        geometry[far] = _NeckGeometry(
            radius_m=tree[(min(far, near), max(far, near))],
            near_index=(near_row[0], near_row[1], near_row[2]),
            far_index=(far_row[0], far_row[1], far_row[2]),
            position_m=(position_row[0], position_row[1], position_row[2]),
        )
    return geometry


def _largest_excess(
    zones: tuple[int, ...], radius: dict[int, float]
) -> tuple[tuple[int, int] | None, float]:
    """The pair ``(farther, nearer)`` of zones of a route with the largest excess of radius
    of the farther one, if one is above 0."""
    worst: tuple[int, int] | None = None
    worst_m = 0.0
    farthest = zones[0]  # the largest radius so far, from the start of the route
    for zone in zones[1:]:
        excess = radius[farthest] - radius[zone]
        if excess > worst_m:
            worst, worst_m = (farthest, zone), excess
        if radius[zone] > radius[farthest]:
            farthest = zone
    return worst, worst_m


def _inversion_tolerance_m(analysis: HotSpotAnalysis) -> float:
    """The largest difference of two hot spot radii that does not count as an inversion (module
    docstring)."""
    diagonal_m = math.hypot(*analysis.field.grid.spacing_m)
    if analysis.field.reference is not DistanceReference.SURFACE:
        return min(analysis.min_prominence_m, DEFAULT_MIN_PROMINENCE_DIAGONALS * diagonal_m)
    return diagonal_m / 2


def _neck_texts_mm(neck_radius_m: float, peak_radius_m: float) -> tuple[str, str]:
    """The radius of a neck and the larger one of the hot spot behind it, in millimeters, for
    a message: two decimals, or more where these would not write the neck as the thinner.
    Both get the same decimals, so that their difference agrees with the deficit."""
    peak_mm = peak_radius_m * 1e3
    # The conversion can round a neck radius just below that of the hot spot onto it.
    neck_mm = min(neck_radius_m * 1e3, math.nextafter(peak_mm, -math.inf))
    decimals = 2
    # Ends: every float has a finite decimal expansion.
    while (neck_text := f"{neck_mm:.{decimals}f}") == (peak_text := f"{peak_mm:.{decimals}f}"):
        decimals += 1
    return neck_text, peak_text


def _difference_text_mm(difference_m: float) -> str:
    """A difference of radii above 0, in millimeters, for a message: two decimals, or more
    where these would write it as 0."""
    text, _ = outside_limit_texts(difference_m * 1e3, 0.0, side="above", value_spec=".2f")
    return text


def _deficit_error_m(analysis: HotSpotAnalysis, neck: ZoneConnection) -> float | None:
    """How much larger the true deficit at a neck can be than the one from the voxel centers
    (module docstring, step 5)."""
    if neck.neck_radius_uncertainty_m is None:
        return None
    return math.hypot(*analysis.field.grid.spacing_m) / 2 + neck.neck_radius_uncertainty_m


class _BodyGaps(NamedTuple):
    """What the mesh tells about gaps between bodies (module docstring, step 7)."""

    after: dict[int, tuple[RouteGap, ...]]  # between the hot spots of a fed zone and the next one
    kept_apart: dict[int, KeptApartBody]  # by zone without a riser
    at_risers: tuple[RiserGap, ...]
    joined: frozenset[tuple[int, int]] | None  # the pairs of bodies that the grid joined


def _body_gaps(
    analysis: HotSpotAnalysis,
    parent: dict[int, int],
    geometry: dict[int, _NeckGeometry],
    paths: dict[int, tuple[int, ...]],
    risers: tuple[int, ...],
) -> _BodyGaps:
    """The gaps between bodies; none when no mesh tells the bodies apart."""
    field = analysis.field
    body_of_face = mesh_bodies(field)
    if body_of_face is None or field.surface_mesh is None:
        return _BodyGaps({}, {}, (), None)
    pairs = near_bodies(field.surface_mesh, field.grid, body_of_face)
    spots = [spot.index for spot in analysis.hot_spots]
    touching = [(link.zone_a, link.zone_b) for link in analysis.connections]
    contacts = find_contacts(field, body_of_face, pairs, analysis.zones, touching)
    after = {}
    if contacts is not None:
        pairs = joined_by_contacts(pairs, contacts)
        ways = {
            far: (spots[far - 1], spots[parent[far] - 1], neck.radius_m)
            for far, neck in geometry.items()
        }
        after = route_gaps(field, analysis.zones, pairs, contacts, parent, ways)
    body_of_zone = body_of_cells(field, body_of_face, spots)
    joined = frozenset(pair.bodies for pair in pairs if pair.joined)
    pairs = with_far_risers(field, body_of_face, pairs, body_of_zone, risers)
    kept_apart = kept_apart_neighbors(
        pairs,
        body_of_zone,
        [z for z in range(1, len(spots) + 1) if z not in risers and z not in paths],
        risers,
        partial(zone_nearest, field, analysis.zones),
        fed=[zone for zone, path in paths.items() if not _gaps_along(path, after)],
    )
    named = {gap.bodies for gaps in after.values() for gap in gaps}
    named |= {near.bodies for near in kept_apart.values()}
    at_risers = riser_gaps(field, analysis.zones, pairs, contacts, body_of_zone, risers, named)
    return _BodyGaps(after, kept_apart, at_risers, joined)


def _gaps_along(
    path: tuple[int, ...], after: dict[int, tuple[RouteGap, ...]]
) -> tuple[RouteGap, ...]:
    """The gaps on a route from its start on, each once: at a neck rather than in a zone."""
    along = [gap for zone in path[:-1] for gap in after.get(zone, ())]
    kept: dict[tuple[int, int], RouteGap] = {}
    for gap in sorted(along, key=lambda gap: -len(gap.zones)):
        kept.setdefault(gap.bodies, gap)
    return tuple(gap for gap in along if kept[gap.bodies] is gap)


def _place_text_mm(place_m: tuple[float, float, float]) -> str:
    x, y, z = (value * 1e3 for value in place_m)
    return f"({x:.1f}, {y:.1f}, {z:.1f}) mm"


def _contact_gap_m(analysis: HotSpotAnalysis) -> float:
    """:attr:`FeedingAnalysis.contact_gap_m` of the routes of ``analysis``."""
    mesh = analysis.field.surface_mesh
    return 0.0 if mesh is None else contact_gap_m(mesh)


def _gap_text_mm(gap_m: float) -> str:
    return f"{format_significant(m_to_mm(gap_m), _GAP_DIGITS)} mm"


def _contact_text(gaps_m: Iterable[float], contact_gap_m: float) -> str:
    """The part of a message about gaps that says that one of them counts as contact in the modulus,
    or nothing. Without it the message seems to contradict the one about the modulus."""
    if any(counts_as_contact(gap_m, contact_gap_m) for gap_m in gaps_m):
        return f"; {contact_note(contact_gap_m)}"
    return ""


def _riser_apart_text(near: KeptApartBody, contact_gap_m: float) -> str:
    """Part of the message about an isolated hot spot next to a riser that does not touch."""
    return (
        f"; riser zone {near.zone} lies behind a gap of {_gap_text_mm(near.gap_m)} at "
        f"{_place_text_mm(near.place_m)} between two separate bodies, which the voxel grid keeps "
        "apart: if it is meant to feed this casting, merge them in CAD and repeat the analysis "
        f"before padding a neck{_contact_text([near.gap_m], contact_gap_m)}; if the gap is meant"
    )


def _kept_apart_text(near: KeptApartBody, contact_gap_m: float) -> str:
    """End of the message about an unfed zone with a body kept apart from its own."""
    which = f"riser zone {near.zone}" if near.has_riser else f"zone {near.zone}, without a riser,"
    return (
        f"; {which} lies behind a gap of {_gap_text_mm(near.gap_m)} at "
        f"{_place_text_mm(near.place_m)} between two separate bodies, which the voxel grid keeps "
        "apart: if they form one casting, merge them in CAD and repeat the analysis; if the gap is "
        f"meant, the zone needs a riser of its own{_contact_text([near.gap_m], contact_gap_m)}"
    )


def _riser_gap_text(gap: RiserGap, contact_gap_m: float) -> str:
    """Message about a gap at a riser zone."""
    where = (
        f"riser zone {gap.zones[0]} runs across"
        if len(gap.zones) == 1
        else f"zones {gap.zones[0]} and {gap.zones[1]} lie on the two sides of"
    )
    return (
        f"{where} a gap between two separate bodies, {_gap_text_mm(gap.gap_m)} at "
        f"{_place_text_mm(gap.place_m)}, which the voxel grid "
        f"{'joined' if gap.joined else 'keeps apart'}: if they form one casting, merge them in CAD "
        "and repeat the analysis; if the gap is meant, nothing feeds across it"
        f"{_contact_text([gap.gap_m], contact_gap_m)}"
    )


def _across_gap_text(
    path: tuple[int, ...], gaps: tuple[RouteGap, ...], contact_gap_m: float
) -> str:
    """Message about a route across gaps between bodies."""
    listed = [
        f"{_gap_text_mm(gap.gap_m)} at {_place_text_mm(gap.place_m)} "
        + (
            f"in zone {gap.zones[0]}"
            if len(gap.zones) == 1
            else f"at the neck between zones {gap.zones[0]} and {gap.zones[1]}"
        )
        for gap in gaps[:MAX_LISTED_PAIRS]
    ]
    if len(gaps) > len(listed):
        listed.append(f"and {len(gaps) - len(listed)} more")
    return (
        f"zone {path[0]} has no riser of its own, and its route to the riser on zone {path[-1]} "
        f"leads across {'a gap' if len(gaps) == 1 else f'{len(gaps)} gaps'} between separate "
        f"bodies that the voxel grid joined ({'; '.join(listed)}): if the bodies form one casting, "
        "merge them in CAD and repeat the analysis; if a gap is meant, nothing feeds across "
        "it: give the part behind it its own riser or put a chill on it"
        f"{_contact_text([gap.gap_m for gap in gaps], contact_gap_m)}"
    )


def _worst_neck(necks: Iterable[NeckCheck]) -> NeckCheck:
    """The check with the largest deficit, the first of equal ones."""
    return max(necks, key=lambda check: check.deficit_m)


def _neck_place_text(neck: NeckCheck) -> str:
    x, y, z = (value * 1e3 for value in neck.position_m)
    return (
        f"between zones {neck.far_zone} and {neck.near_zone} at voxel {neck.far_index} "
        f"({x:.1f}, {y:.1f}, {z:.1f}) mm"
    )


def _measured_text_mm(difference_m: float) -> str:
    return f"{difference_m * 1e3:.2f}"


def _grid_error_text(error_m: float | None, routes: str) -> str:
    if error_m is None:
        return ""
    return (
        f" (because of the voxel grid the deficit on {routes} can be larger, by at most "
        f"{deficit_error_mm(error_m):.2f} mm)"
    )


def _same_neck_warning(routes: Sequence[FeedingRoute], tolerance_m: float) -> RuleWarning:
    """The one warning for isolated hot spots whose routes have the same worst neck."""

    def on_routes(some: Sequence[FeedingRoute]) -> str:
        if len(some) == len(routes):
            return "on all of these routes"
        zones = [route.zone for route in some]
        others = [route.zone for route in routes if route.zone not in zones]
        if len(others) < len(zones):  # the shorter list
            return "on all of these routes except " + (
                f"that of zone {others[0]}"
                if len(others) == 1
                else f"those of zones {', '.join(map(str, others))}"
            )
        if len(zones) == 1:
            return f"on the route of zone {zones[0]}"
        return f"on the routes of zones {', '.join(map(str, zones))}"

    worst = _worst_neck(_worst_neck(route.necks) for route in routes)
    largest_m = worst.deficit_m
    neck_text, peak_text = _neck_texts_mm(worst.neck_radius_m, worst.far_peak_radius_m)
    message = (
        f"zones {', '.join(str(route.zone) for route in routes)} have no riser of their own and "
        f"are isolated hot spots: from the riser on zone {routes[0].riser_zone} they can only be "
        "fed through necks thinner than the hot spot behind them (Heuvers criterion); the worst "
        f"neck is the same for all of them, {_neck_place_text(worst)}, and has a radius of "
        f"{neck_text} mm against up to {peak_text} mm of hot spot {worst.far_peak_zone}"
    )
    if more := [r for r in routes if sum(neck.deficit_m > 0.0 for neck in r.necks) > 1]:
        message += f"; {on_routes(more)} other necks are too thin as well"
    if inverted := [r for r in routes if r.inversion is not None]:
        most = max(inverted, key=lambda route: route.inversion_m)
        assert most.inversion is not None
        message += (
            f"; {on_routes(inverted)} a zone farther from the riser is thicker than a nearer one, "
            f"by up to {_difference_text_mm(most.inversion_m)} mm (zone {most.inversion[0]} "
            f"against zone {most.inversion[1]}), so padding the necks alone is not enough"
        )
    if undecided := [r for r in routes if _measured_text_mm(r.undecided_inversion_m) != "0.00"]:
        most = max(undecided, key=lambda route: route.undecided_inversion_m)
        assert most.undecided_inversion is not None
        message += (
            f"; {on_routes(undecided)} a zone farther from the riser measures thicker than a "
            f"nearer one, by up to {_measured_text_mm(most.undecided_inversion_m)} mm (zone "
            f"{most.undecided_inversion[0]} against zone {most.undecided_inversion[1]}), "
            "too little for this voxel grid to tell which is thicker (limit "
            f"{_measured_text_mm(tolerance_m)} mm); if it is "
            "thicker, padding the necks alone is not enough"
        )
    message += (
        ": give each of these zones its own riser, pad the necks on their routes by up to "
        f"{_difference_text_mm(largest_m)} mm of radius, or put a chill on each"
    )
    bounds = [
        route.max_deficit_m + route.max_deficit_error_m
        for route in routes
        if route.max_deficit_error_m is not None
    ]
    message += _grid_error_text(max(bounds) - largest_m if bounds else None, "these routes")
    return RuleWarning(
        code=WarningCode.OUT_OF_RANGE,
        quantity=FEEDING_HEUVERS_DEFICIT_QUANTITY,
        value=largest_m,
        message=message,
    )


def _casting_warnings(routes: Sequence[FeedingRoute], tolerance_m: float) -> list[RuleWarning]:
    """The warnings of the routes, with one for the isolated hot spots behind the same worst neck,
    at the place of the first (module docstring)."""
    groups: dict[tuple[int, int], list[FeedingRoute]] = {}
    keys: dict[int, tuple[int, int]] = {}
    for route in routes:
        alone = route.kept_apart is not None or not route.necks
        if alone or [w.quantity for w in route.warnings] != [FEEDING_HEUVERS_DEFICIT_QUANTITY]:
            continue
        worst = _worst_neck(route.necks)
        keys[route.zone] = (worst.far_zone, worst.near_zone)
        groups.setdefault(keys[route.zone], []).append(route)
    listed: list[RuleWarning] = []
    for route in routes:
        same = groups[keys[route.zone]] if route.zone in keys else [route]
        if len(same) == 1:
            listed.extend(route.warnings)
        elif route is same[0]:
            listed.append(_same_neck_warning(same, tolerance_m))
    return listed


def deficit_error_mm(error_m: float) -> float:
    """``error_m`` (:attr:`FeedingRoute.max_deficit_error_m`) in millimeters, rounded up to two
    decimals: a text says "at most"."""
    return math.ceil(error_m * 1e5) / 100


def feeding_routes(analysis: HotSpotAnalysis, riser_zones: Iterable[int]) -> FeedingAnalysis:
    """Feeding routes and the Heuvers check for every zone without a riser (module
    docstring).

    Args:
        analysis: Result of :func:`mrfoundry.analysis.hot_spots.find_hot_spots`.
        riser_zones: Labels of the zones that carry a riser (:attr:`HotSpot.zone`). A
            riser zone is assumed to be fed at its hot spot; nothing is checked inside it
            (module docstring, "Riser position"). May be empty: then every zone is unfed.

    Returns:
        The routes of the zones without a riser, with their Heuvers checks and warnings:
        one warning for every zone without a riser, joined in the list for the casting where
        isolated hot spots have the same worst neck, and one for every gap at the riser zones that
        no route names (module docstring).

    Raises:
        TypeError: If ``analysis`` is not a :class:`HotSpotAnalysis` or a riser zone is not
            an integer.
        ValueError: If a riser zone is not a zone label of the analysis, if a hot spot
            radius, a neck radius or the threshold is not finite, or if a neck radius is
            not found on the boundary of its two zones (an analysis that was not built by
            :func:`~mrfoundry.analysis.hot_spots.find_hot_spots` from its own zones).
    """
    if not isinstance(analysis, HotSpotAnalysis):
        raise TypeError(f"feeding_routes takes a HotSpotAnalysis, got {type(analysis).__name__}")
    zone_count = len(analysis.hot_spots)
    risers = _riser_zone_labels(riser_zones, zone_count)
    _check_finite(analysis)
    inversion_tolerance_m = _inversion_tolerance_m(analysis)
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
    # The routes form a tree: every neck of a route joins a zone to its parent.
    used = {(min(zone, parent[zone]), max(zone, parent[zone])) for zone in paths}
    voxels = _neck_voxels(analysis, {edge: tree[edge] for edge in sorted(used)})
    missing = sorted(used - voxels.keys())
    if missing:
        a, b = missing[0]
        raise ValueError(
            f"the neck radius {tree[(a, b)]!r} m between zones {a} and {b} is not the smaller "
            f"distance of any voxel pair on their boundary; the analysis does not match its "
            f"zones and distance field"
        )
    geometry = _neck_geometry(analysis, parent, tree, voxels, sorted(paths))
    connections = {(c.zone_a, c.zone_b): c for c in analysis.connections}
    contact_m = _contact_gap_m(analysis)
    after, kept_apart, at_risers, joined = _body_gaps(analysis, parent, geometry, paths, risers)
    # One check per neck and far peak, shared by all the routes through that neck that see
    # the same far peak (the checks are immutable).
    checks_by_peak: dict[tuple[int, int], NeckCheck] = {}

    routes: list[FeedingRoute] = []
    for zone in range(1, zone_count + 1):
        if zone in risers:
            continue
        if zone not in paths:
            near = kept_apart.get(zone)
            warning = RuleWarning(
                code=WarningCode.OUT_OF_RANGE,
                quantity=FEEDING_UNFED_ZONE_QUANTITY,
                value=radius[zone],
                message=(
                    f"zone {zone} (hot spot of inscribed radius {radius[zone] * 1e3:.2f} mm) "
                    "is in a body without a riser zone: it is not fed"
                    + ("" if near is None else _kept_apart_text(near, contact_m))
                ),
            )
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
                    kept_apart=near,
                )
            )
            continue
        path = paths[zone]
        checks: list[NeckCheck] = []
        peak_zone = path[0]
        for far in path[:-1]:
            if radius[far] > radius[peak_zone] or (
                radius[far] == radius[peak_zone] and far < peak_zone
            ):
                peak_zone = far
            check = checks_by_peak.get((far, peak_zone))
            if check is None:
                neck = geometry[far]
                connection = connections[(min(far, parent[far]), max(far, parent[far]))]
                check = NeckCheck(
                    near_zone=parent[far],
                    far_zone=far,
                    neck_radius_m=neck.radius_m,
                    near_index=neck.near_index,
                    far_index=neck.far_index,
                    position_m=neck.position_m,
                    far_peak_zone=peak_zone,
                    far_peak_radius_m=radius[peak_zone],
                    deficit_m=max(0.0, radius[peak_zone] - neck.radius_m),
                    deficit_error_m=_deficit_error_m(analysis, connection),
                    neck_radius_uncertainty_m=connection.neck_radius_uncertainty_m,
                    neck_radius_uncertainty_above_m=connection.neck_radius_uncertainty_above_m,
                )
                checks_by_peak[(far, peak_zone)] = check
            checks.append(check)
        excess, excess_m = _largest_excess(path, radius)
        inversion, undecided = (
            (excess, None) if excess_m > inversion_tolerance_m else (None, excess)
        )
        max_deficit_m = max(check.deficit_m for check in checks)
        bounds = [
            check.deficit_m + check.deficit_error_m
            for check in checks
            if check.deficit_error_m is not None
        ]
        max_deficit_error_m = max(bounds) - max_deficit_m if bounds else None
        warnings: list[RuleWarning] = []
        gaps = _gaps_along(path, after)
        if gaps:
            warnings.append(
                RuleWarning(
                    code=WarningCode.OUT_OF_RANGE,
                    quantity=FEEDING_ACROSS_GAP_QUANTITY,
                    value=max_deficit_m,
                    message=_across_gap_text(path, gaps, contact_m),
                )
            )
        elif max_deficit_m > 0.0:
            worst = _worst_neck(checks)
            neck_text, peak_text = _neck_texts_mm(worst.neck_radius_m, worst.far_peak_radius_m)
            message = (
                f"zone {zone} has no riser of its own and is an isolated hot spot: from the "
                f"riser on zone {path[-1]} it can only be fed through necks thinner than the "
                f"hot spot behind them (Heuvers criterion); the worst, "
                f"{_neck_place_text(worst)}, has a radius of "
                f"{neck_text} mm against {peak_text} mm of hot spot {worst.far_peak_zone}"
            )
            if inversion is not None:
                message += (
                    f"; zone {inversion[0]}, farther from the riser, is thicker than zone "
                    f"{inversion[1]} by {_difference_text_mm(excess_m)} mm, so padding the "
                    f"necks alone is not enough"
                )
            elif undecided is not None and _measured_text_mm(excess_m) != "0.00":
                message += (
                    f"; zone {undecided[0]}, farther from the riser, measures {excess_m * 1e3:.2f} "
                    f"mm thicker than zone {undecided[1]}, too little for this voxel grid to "
                    f"tell which is thicker (limit {inversion_tolerance_m * 1e3:.2f} mm); if it is "
                    f"thicker, padding the necks alone is not enough"
                )
            near = kept_apart.get(zone)
            message += ":" if near is None else f"{_riser_apart_text(near, contact_m)},"
            message += (
                " give the zone its own riser, pad the necks on its route by up to "
                f"{_difference_text_mm(max_deficit_m)} mm of radius, or put a chill on it"
            )
            message += _grid_error_text(max_deficit_error_m, "this route")
            warnings.append(
                RuleWarning(
                    code=WarningCode.OUT_OF_RANGE,
                    quantity=FEEDING_HEUVERS_DEFICIT_QUANTITY,
                    value=max_deficit_m,
                    message=message,
                )
            )
        routes.append(
            FeedingRoute(
                zone=zone,
                riser_zone=path[-1],
                zones=path,
                necks=tuple(checks),
                bottleneck_radius_m=min(check.neck_radius_m for check in checks),
                max_deficit_m=max_deficit_m,
                inversion=inversion,
                inversion_m=0.0 if inversion is None else excess_m,
                warnings=tuple(warnings),
                max_deficit_error_m=max_deficit_error_m,
                undecided_inversion=undecided,
                undecided_inversion_m=0.0 if undecided is None else excess_m,
                gaps=gaps,
                kept_apart=kept_apart.get(zone),
            )
        )
    all_warnings = _casting_warnings(routes, inversion_tolerance_m)
    all_warnings.extend(
        RuleWarning(
            code=WarningCode.OUT_OF_RANGE,
            quantity=FEEDING_RISER_GAP_QUANTITY,
            value=gap.gap_m,
            message=_riser_gap_text(gap, contact_m),
        )
        for gap in at_risers
    )
    return FeedingAnalysis(
        analysis=analysis,
        riser_zones=risers,
        routes=tuple(routes),
        inversion_tolerance_m=inversion_tolerance_m,
        warnings=tuple(all_warnings),
        riser_gaps=at_risers,
        joined_bodies=joined,
    )
