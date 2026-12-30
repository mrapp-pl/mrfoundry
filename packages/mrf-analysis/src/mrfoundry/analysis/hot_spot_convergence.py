"""Grid convergence of the hot spots: the hot-spot set at spacing h and h/2 (ADR 0011).

ADR 0011 ("To verify") asks for the convergence h vs h/2 of the number and the positions of
the hot spots. :func:`hot_spot_convergence` runs the M0 study
(:func:`~mrfoundry.analysis.convergence.convergence_study`: two grids of the same surface
mesh, requested spacing ``h`` and ``h / 2``, same alignment), finds the hot spots on both
distance fields with :func:`~mrfoundry.analysis.hot_spots.find_hot_spots` and compares the
two sets with :func:`compare_hot_spots`:

* the number of hot spots at both spacings;
* the matched pairs, with the shift of the reported position, whether the coarse position
  lies where the fine grid places the hot spot, and the change of the inscribed radius;
* the hot spots without a match on either grid;
* the necks between the matched hot spots, with the change of the widest way between them.

When the counts differ, a hot spot is unmatched or the position of a matched hot spot
moves out of the place the fine grid gives it, the hot-spot set depends on the grid, and
the comparison carries a warning (rule 11). So do two hot spots that only one
grid joins, or whose widest way changes by more than the grids allow.

Grids
-----

The two analyses must be a coarse and a fine grid of the same casting: the fine voxel
edge is not longer than the coarse one on any axis and shorter on at least one, and the
boxes of the solid voxels of the two grids overlap. :func:`compare_hot_spots` raises a
``ValueError`` otherwise (two equal grids, swapped arguments, or two castings that do not
share a point). It cannot tell two overlapping castings apart; that is up to the caller,
and :func:`hot_spot_convergence` builds both grids from one surface mesh.

Matching
--------

A coarse and a fine hot spot can be a pair only when the distance between their reported
positions (:attr:`~mrfoundry.analysis.hot_spots.HotSpot.position_m`) is at most the
**match tolerance** of the pair (see below): a larger distance means that the two cannot
be the same hot spot. Among the admissible pairs, every hot spot is matched at most once,
and the matching takes as many pairs as possible and, among those, the smallest sum of the
distances (an optimal assignment, :func:`scipy.optimize.linear_sum_assignment`). A coarse
hot spot whose nearest fine hot spot is taken by a closer one is therefore still matched
to another fine hot spot within its tolerance, if one is left, and neither grid is
preferred: the same pairs come out with the roles of the two grids exchanged (up to ties
in the sum). Every hot
spot that is not matched is unmatched: either no hot spot of the other grid is within the
tolerance, or all those within it are matched to others, so this grid has more hot spots
there than the other one.

Match tolerance
---------------

The tolerance is derived from the grids, separately for every hot spot, as an upper bound
on how far the true location of the hot spot can lie from its reported position on that
grid (its **reach** ``r``). If the coarse and the fine hot spot describe the same true
maximum ``x*`` of the distance to the surface, the triangle inequality gives
``|p_coarse - p_fine| <= |p_coarse - x*| + |x* - p_fine| <= r_coarse + r_fine``, so the
tolerance of a pair is ``r_coarse + r_fine``. A larger distance means that the two hot
spots cannot be the same one, as far as the two grids can tell.

The reach of one hot spot follows from the accuracy of the distance field
(:mod:`.hot_spots`, "Threshold"). Let ``R`` be the true inscribed radius at ``x*``, ``g``
the voxel diagonal ``|spacing|`` of the grid, ``c`` the center of the voxel that holds
``x*`` and ``D`` the distance field of the grid:

1. Every point of a voxel lies within half a diagonal of its center
   (:data:`CELL_REACH_DIAGONALS`), so ``|x* - c| <= g / 2``. The true distance is
   1-Lipschitz, so the true distance at ``c`` is at least ``R - g / 2``.
2. A field measured to the surface (:attr:`~mrfoundry.analysis.edt_field.
   DistanceReference.SURFACE`, the field of a generated grid) holds the true distance, so
   ``D(c) >= R - g / 2``. The field of a bare grid never underestimates it, so the same holds.
3. The peak of the hot spot in a field measured to the surface is at most ``R``, so
   ``D(c) >= D_peak - g / 2``. The field of a bare grid overestimates the true distance by up
   to one diagonal in general (:mod:`.hot_spots`, "Threshold"): its peak is at most ``R + g``,
   and only ``D(c) >= D_peak - 1.5 g`` is guaranteed. The overestimate at the peak is much
   smaller in practice, because the peak lies deep inside the solid, where the nearest surface
   is a face and not an edge or a corner.
4. The **position region** of the hot spot is the connected set of voxels of its feeding
   zone, containing the peak, whose distance is at least ``D_peak - g``
   (:data:`POSITION_REGION_DEPTH_DIAGONALS` = 1 diagonal) and, like the core
   (:mod:`.hot_spots`, "Core and position"), above the highest saddle of an unresolved
   maximum of the zone (:attr:`~mrfoundry.analysis.hot_spots.HotSpot.unresolved_saddle_m`).
   Beyond that saddle lies the other maximum, which may be a separate hot spot that the
   grid does not resolve (:mod:`.hot_spots`, "Warnings"); without the cut the region would
   reach over the neck into it. For a field measured to the surface this depth is twice the
   bound of step 3. For the field of a bare grid it is a measured tolerance: on 400 spheres
   and rotated cubes (radius 1.2 to 5 voxels, spacing anisotropic up to 1:3) and 60 T0-type
   solids the voxel holding the true center always lay in the position region, and the largest
   distance from the true center to the reported position was 0.42 of the reach.
   ``test_reach_covers_the_true_hot_spot`` checks it on the T0 solids. With the default
   prominence threshold (one diagonal) the position region is the core of the hot spot, also
   when the zone holds an unresolved maximum.

Hence ``|p - x*| <= |p - c| + |c - x*| <= max over the region of |p - v| + g / 2``: the
reach is the largest distance from the reported position to a voxel center of the position
region plus half a voxel diagonal (and the rounding of the voxel centers). It is a few voxel
diagonals for a compact hot spot (2.5 diagonals for a cube whose faces lie on voxel faces)
and spans the mid-plane of a plate or the axis of a bar, where the position of the hot spot
is not determined by the geometry either. The bound rests on the depth of step 4 and assumes
that the voxel ``c`` lies in the feeding zone of the hot spot and is connected to its peak
above ``D_peak - g`` and above the highest saddle of an unresolved maximum of the zone: a
true maximum beyond that saddle is taken to be a separate hot spot. It is a numerical
tolerance derived from the grids, not a physical constant.

Position convergence
--------------------

The match tolerance only decides whether two hot spots can be the same one. Where a
position region is large, so is the tolerance: two grids that merge a bar and the blocks at
its ends into one hot spot can report positions tens of millimeters apart and still be a
pair. Whether the position has converged is a separate, finer test, with the fine grid as
the reference (as in the M0 study):

* By step 4, every true location of the fine hot spot lies within half a fine diagonal of
  a voxel center of its position region (the **fine position region**). Where the
  geometry does not fix one point (the mid-plane of a plate), the region spans all of
  them.
* The coarse grid can report a position only at a voxel center; at best, the center of
  the voxel that holds a true location, within half a coarse diagonal of it (step 1).

So a coarse position that agrees with the fine grid lies within ``(g_coarse + g_fine) / 2``
(:data:`CELL_REACH_DIAGONALS` times the sum of the two diagonals, the **offset limit**) of a
voxel center of the fine position region. The distance from the coarse position to the
nearest such center is the **offset** of the pair. A larger offset means that the coarse
grid puts the hot spot where the fine grid shows it is not, and the pair carries a
warning. The test does not ask a plate's hot spot to sit at one point of the mid-plane,
which the geometry does not determine. It does catch a coarse position in the middle of a
bar whose fine hot spot sits in the block at its end, as long as the fine position region
does not reach into the bar: when the distance along the bar lies more than the depth of
step 4 below the fine peak, or when the block at the other end is an unresolved maximum of
the fine zone, at whose saddle the region stops (step 4). A bar whose distance lies within
one fine diagonal of the block's peak, without such a saddle, is part of the fine position
region: the fine grid does not tell it from the block either, and a coarse position in it
counts as converged.

The inscribed radius of a pair is reported as a change, not checked against a bound: the
convergence of the maximum of the distance field is the M0 study.

Neck convergence
----------------

The check compares, for every two matched hot spots whose zones have a neck on at least one grid,
how large a ball can get from the one to the other. On each grid this is the **widest way** between
the two zones through any zones: the largest radius ``b`` that the narrowest neck of a way has. For
a neck of a feeding route it is the radius of the neck itself.

It is not enough to compare the necks one by one. Where several zones meet around a point, the
position of the grid decides which two of them touch across it, on every grid anew, while a way at
least as wide leads around the point on both. So a neck that only one grid has is no disagreement
by itself.

The bounds of :mod:`.hot_spots`, "Neck radius", say that the true radius ``n`` lies between
``sqrt(b^2 - g^2 / 4)`` (0 for ``b <= g / 2``) and ``b + g / 2``, with ``g`` the voxel diagonal of
the grid. The two grids agree when their two ranges share a value. The distance from the larger
``b`` down to the lower end of its range, plus ``g / 2`` of the other grid, is therefore the
**radius limit** on the change of ``b``. The rounding error of the two field values is added. The
limit is at most half the sum of the two voxel diagonals, apart from this rounding.

A change so small that the rounding of the coordinates and of the field can make it has no
direction: a file in inches can give a larger ``b`` on the one grid, and the same model in
millimeters on the other. It gets the smaller of the limits for the two directions, which holds
whichever ``b`` is larger (issue #2954).

This takes ``n`` to be the same number for both grids, although each measures it between its own two
hot spot voxels. It is, when the two voxels of a matched pair are joined by a way on which the
distance is nowhere below ``n``, as it is when both lie on the same hot spot. A larger change means
that the ways, or the hot spots they join, are not the same. It cannot come from the grid error
alone, because both ranges hold ``n``. So a change within the limit does not show that the radius is
accurate: a neck with less than one voxel across passes as well. How accurate a radius is, its
range says.

* **No way on one grid.** When one grid joins two hot spots and the other does not, the necks have
  not converged, whatever the radius: a zone is fed on one grid and not on the other.
* **No bound.** The field of a bare grid (:mod:`mrfoundry.analysis.edt_field`: also used when
  bodies face each other across less than a voxel diagonal) has no bound on the radius, so when
  either grid has such a field, there is no limit and the change is reported but not checked. It
  does not count as a disagreement, and one warning says how many necks were not checked.
* **A hot spot without a match** has a warning of its own, so its necks are not compared.

All quantities are SI. Nothing here is a physical constant.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any, Final, Literal

import numpy as np

from mrfoundry.analysis._checks import real_number_as_float
from mrfoundry.analysis._provenance import warning_provenance
from mrfoundry.analysis.convergence import REFINEMENT_FACTOR, ConvergenceStudy, convergence_study
from mrfoundry.analysis.edt_field import DistanceField
from mrfoundry.analysis.hot_spots import (
    HOT_SPOT_METHOD,
    HOT_SPOT_METHOD_VERSION,
    HOT_SPOT_UNDECIDED_VOLUME_QUANTITY,
    HOT_SPOT_UNDECIDED_ZONES_QUANTITY,
    HotSpot,
    HotSpotAnalysis,
    _neck_uncertainties_m,
    _widest_ways_m,
    difference_rounding_m,
    find_hot_spots,
)
from mrfoundry.analysis.inscribed_radius import INSCRIBED_RADIUS_ERROR_QUANTITY
from mrfoundry.core.limit_text import outside_limit_texts
from mrfoundry.core.units import m_to_mm, mm_text
from mrfoundry.core.validity import RuleWarning, ValidityRange, WarningCode
from mrfoundry.mesh import DEFAULT_ALIGNMENT, Alignment
from mrfoundry.mesh.alignment import FLOAT32_EPS
from mrfoundry.mesh.narrow_places import BALL_TOLERANCE, NARROW_PLACE_QUANTITY
from mrfoundry.mesh.resolution import (
    HIDDEN_SECTION_QUANTITY,
    MIN_VOXELS_ACROSS_WALL,
    VOXELS_ACROSS_WALL_QUANTITY,
    WALL_ESTIMATE_UNCERTAINTY_VOXELS,
)

if TYPE_CHECKING:
    from mrfoundry.analysis.distance_analysis import DistanceAnalysis
    from mrfoundry.geometry.surface_mesh import SurfaceMesh

__all__ = [
    "CELL_REACH_DIAGONALS",
    "HOT_SPOT_CONVERGENCE_NAME",
    "HOT_SPOT_CONVERGENCE_VERSION",
    "HOT_SPOT_COUNT_CHANGE_QUANTITY",
    "HOT_SPOT_POSITION_OFFSET_QUANTITY",
    "HOT_SPOT_UNMATCHED_QUANTITY",
    "NECK_RADIUS_CHANGE_QUANTITY",
    "NECK_RADIUS_UNCHECKED_QUANTITY",
    "NECK_UNMATCHED_QUANTITY",
    "POSITION_REGION_DEPTH_DIAGONALS",
    "POSITION_ROUNDING_EPS64",
    "GridName",
    "HotSpotComparison",
    "HotSpotConvergence",
    "HotSpotMatch",
    "NeckComparison",
    "UnmatchedHotSpot",
    "compare_hot_spots",
    "coordinate_rounding_m",
    "hot_spot_convergence",
    "position_reach_m",
    "position_regions_m",
]

HOT_SPOT_CONVERGENCE_NAME: Final = "mrfoundry.analysis.hot_spot_convergence"
"""Name of this comparison in the provenance."""

HOT_SPOT_CONVERGENCE_VERSION: Final = "4"
"""Version of the comparison. Bump it whenever the same two analyses would give different
matches or warnings."""

POSITION_ROUNDING_EPS64: Final = 16.0
"""Rounding of the distance between two voxel centers, in double-precision epsilons of the
largest coordinate of the grids. A center takes two roundings along each of the three axes and
the origins of the grids carry a few of their own; a numerical allowance, not a physical
constant."""

CELL_REACH_DIAGONALS: Final = 0.5
"""Largest distance from a voxel center to a point of its voxel, in voxel diagonals: the
half diagonal, a property of the box (module docstring, "Match tolerance", step 1)."""

POSITION_REGION_DEPTH_DIAGONALS: Final = 1.0
"""Depth of the position region below the peak, in voxel diagonals. A measured numerical
tolerance (module docstring, "Match tolerance", step 4), not a derived bound and not a
physical constant: the guaranteed bound would be 1.5 diagonals, but no tested solid needed
more than the half diagonal of the sampling (step 2) plus a small overestimate at the
peak."""

_NOT_ABOUT_EXISTENCE: Final = frozenset(
    {
        # Which zone some metal belongs to. Its hot spots are found either way.
        HOT_SPOT_UNDECIDED_VOLUME_QUANTITY,
        HOT_SPOT_UNDECIDED_ZONES_QUANTITY,
        # The largest sphere, which hot spots do not use.
        INSCRIBED_RADIUS_ERROR_QUANTITY,
    }
)
"""Quantity names of the warnings about a grid that cannot hide or invent a hot spot, so that they
leave the agreement of two grids alone (:attr:`HotSpotConvergence.doubtful_warnings`)."""

_ABOUT_THE_WALL_ESTIMATE: Final = frozenset({HIDDEN_SECTION_QUANTITY, NARROW_PLACE_QUANTITY})
"""Quantity names of the warnings that the thinnest-wall estimate is too large. Their value is the
thickness of the metal it misses."""

HOT_SPOT_COUNT_CHANGE_QUANTITY: Final = "hot_spot_count_change"
"""Quantity name of the warning about a different number of hot spots on the two grids
(fine count minus coarse count, valid only at 0)."""

HOT_SPOT_UNMATCHED_QUANTITY: Final = "hot_spot_unmatched"
"""Quantity name of the warning about a hot spot without a match on the other grid."""

HOT_SPOT_POSITION_OFFSET_QUANTITY: Final = "hot_spot_position_offset"
"""Quantity name of the warning about a matched hot spot whose coarse position lies outside
the place the fine grid gives it (the offset of the pair, valid up to its offset limit;
module docstring, "Position convergence")."""

NECK_RADIUS_CHANGE_QUANTITY: Final = "neck_radius_change"
"""Quantity name of the warning about a neck whose widest way changes by more than its limit (the
size of the change in meters, valid up to the limit; module docstring, "Neck convergence")."""

NECK_UNMATCHED_QUANTITY: Final = "neck_unmatched"
"""Quantity name of the warning about a neck between two matched hot spots that are not joined at
all on the other grid; its value is the radius of the neck, in meters."""

NECK_RADIUS_UNCHECKED_QUANTITY: Final = "neck_radius_unchecked"
"""Quantity name of the warning about necks whose radius has no known limit, so that its change was
not checked; its value is their number."""

GridName = Literal["coarse", "fine"]

_STRUCTURE_26: Final = np.ones((3, 3, 3), dtype=bool)


def _voxel_diagonal_m(analysis: HotSpotAnalysis) -> float:
    return math.sqrt(math.fsum(step * step for step in analysis.field.grid.spacing_m))


def position_regions_m(
    analysis: HotSpotAnalysis,
) -> list[np.ndarray[Any, np.dtype[np.float64]]]:
    """Voxel centers of the position region of every hot spot (module docstring, "Match
    tolerance", step 4), one ``(n, 3)`` array per hot spot, in the order of the zone labels.

    Like the core, the region keeps only the voxels above the highest saddle of an
    unresolved maximum of the zone, so it does not reach over the neck to that maximum.
    """
    grid = analysis.field.grid
    values = analysis.field.values_m
    spacing = np.asarray(grid.spacing_m, dtype=np.float64)
    origin = np.asarray(grid.origin_m, dtype=np.float64)
    depth = POSITION_REGION_DEPTH_DIAGONALS * _voxel_diagonal_m(analysis)
    from scipy import ndimage  # heavy: keep it off the import path of the CLI

    boxes = ndimage.find_objects(analysis.zones)
    regions: list[np.ndarray[Any, np.dtype[np.float64]]] = []
    for spot in analysis.hot_spots:
        box = boxes[spot.zone - 1]
        assert box is not None  # every zone holds at least its peak voxel
        start = np.array([s.start for s in box], dtype=np.int64)
        # The core of the hot spot carries the same allowance for the rounding of the field.
        rounding = difference_rounding_m(analysis.field, spot.inscribed_radius_m)
        candidate = (analysis.zones[box] == spot.zone) & (
            values[box] >= spot.inscribed_radius_m - depth - rounding
        )
        if spot.unresolved_saddle_m is not None:
            # The peak lies above the saddle (its prominence is positive), so it stays in.
            candidate &= values[box] > spot.unresolved_saddle_m + rounding
        labels, _ = ndimage.label(candidate, structure=_STRUCTURE_26)
        peak = tuple(int(i) for i in np.asarray(spot.peak_index, dtype=np.int64) - start)
        region = np.argwhere(labels == labels[peak]) + start
        regions.append(origin + (region + 0.5) * spacing)
    return regions


def _reach_m(
    analysis: HotSpotAnalysis, regions_m: list[np.ndarray[Any, np.dtype[np.float64]]]
) -> tuple[float, ...]:
    # With the rounding of the voxel centers, so that a distance that equals the match tolerance is
    # within it.
    margin = CELL_REACH_DIAGONALS * _voxel_diagonal_m(analysis) + _position_rounding_m(analysis)
    return tuple(
        float(np.linalg.norm(centers - np.asarray(spot.position_m), axis=1).max()) + margin
        for spot, centers in zip(analysis.hot_spots, regions_m, strict=True)
    )


def position_reach_m(analysis: HotSpotAnalysis) -> tuple[float, ...]:
    """Reach of every hot spot: a bound on the distance from its reported position to its
    true location (module docstring, "Match tolerance").

    Args:
        analysis: Result of :func:`~mrfoundry.analysis.hot_spots.find_hot_spots`.

    Returns:
        One reach in meters per hot spot, in the order of the zone labels.
    """
    return _reach_m(analysis, position_regions_m(analysis))


@dataclass(frozen=True)
class HotSpotMatch:
    """A hot spot of the coarse grid matched to one of the fine grid.

    Attributes:
        coarse_zone: Zone label of the hot spot on the coarse grid.
        fine_zone: Zone label of the hot spot on the fine grid.
        coarse_position_m: Reported position on the coarse grid.
        fine_position_m: Reported position on the fine grid.
        shift_m: Distance between the two positions.
        coarse_reach_m: Reach of the coarse hot spot (:func:`position_reach_m`).
        fine_reach_m: Reach of the fine hot spot.
        coarse_inscribed_radius_m: Inscribed radius on the coarse grid.
        fine_inscribed_radius_m: Inscribed radius on the fine grid.
        offset_m: Distance from the coarse position to the nearest voxel center of the
            position region of the fine hot spot (module docstring, "Position
            convergence").
        offset_limit_m: The largest offset of a coarse position that agrees with the fine
            grid: half the sum of the two voxel diagonals, plus the rounding of the voxel
            centers (:data:`POSITION_ROUNDING_EPS64`).
        warning: The warning about the position (rule 11) when the offset exceeds its
            limit, otherwise ``None``.
    """

    coarse_zone: int
    fine_zone: int
    coarse_position_m: tuple[float, float, float]
    fine_position_m: tuple[float, float, float]
    shift_m: float
    coarse_reach_m: float
    fine_reach_m: float
    coarse_inscribed_radius_m: float
    fine_inscribed_radius_m: float
    offset_m: float
    offset_limit_m: float
    warning: RuleWarning | None = None

    @property
    def tolerance_m(self) -> float:
        """Match tolerance of the pair: the sum of the two reaches."""
        return self.coarse_reach_m + self.fine_reach_m

    @property
    def radius_change_m(self) -> float:
        """Inscribed radius on the fine grid minus the one on the coarse grid."""
        return self.fine_inscribed_radius_m - self.coarse_inscribed_radius_m

    @property
    def position_converged(self) -> bool:
        """Whether the coarse position lies where the fine grid places the hot spot: the
        offset is within its limit."""
        return self.offset_m <= self.offset_limit_m

    def to_provenance(self) -> dict[str, Any]:
        """JSON-serializable record of the match."""
        return {
            "zones": {"coarse": self.coarse_zone, "fine": self.fine_zone},
            "position_m": {
                "coarse": list(self.coarse_position_m),
                "fine": list(self.fine_position_m),
            },
            "shift_m": self.shift_m,
            "reach_m": {"coarse": self.coarse_reach_m, "fine": self.fine_reach_m},
            "tolerance_m": self.tolerance_m,
            "offset_m": self.offset_m,
            "offset_limit_m": self.offset_limit_m,
            "position_converged": self.position_converged,
            "inscribed_radius_m": {
                "coarse": self.coarse_inscribed_radius_m,
                "fine": self.fine_inscribed_radius_m,
            },
            "radius_change_m": self.radius_change_m,
        }


@dataclass(frozen=True)
class UnmatchedHotSpot:
    """A hot spot without a match on the other grid.

    Attributes:
        grid: The grid the hot spot was found on.
        zone: Its zone label on that grid.
        position_m: Its reported position.
        inscribed_radius_m: Its inscribed radius.
        reach_m: Its reach (:func:`position_reach_m`).
        nearest_zone: Zone label of the nearest hot spot on the other grid, ``None`` when
            the other grid has none.
        nearest_distance_m: Distance to that hot spot.
        nearest_tolerance_m: Match tolerance with that hot spot (the sum of the reaches).
            A distance within it means that the nearest hot spot, and every other one
            within the tolerance, is matched to another hot spot.
        warning: The warning about the hot spot (rule 11).
    """

    grid: GridName
    zone: int
    position_m: tuple[float, float, float]
    inscribed_radius_m: float
    reach_m: float
    nearest_zone: int | None
    nearest_distance_m: float | None
    nearest_tolerance_m: float | None
    warning: RuleWarning

    def to_provenance(self) -> dict[str, Any]:
        """JSON-serializable record of the unmatched hot spot."""
        return {
            "grid": self.grid,
            "zone": self.zone,
            "position_m": list(self.position_m),
            "inscribed_radius_m": self.inscribed_radius_m,
            "reach_m": self.reach_m,
            "nearest_zone": self.nearest_zone,
            "nearest_distance_m": self.nearest_distance_m,
            "nearest_tolerance_m": self.nearest_tolerance_m,
        }


@dataclass(frozen=True)
class NeckComparison:
    """Two matched hot spots whose zones have a neck on at least one grid (module docstring,
    "Neck convergence").

    Attributes:
        coarse_zones: Labels of the two zones on the coarse grid.
        fine_zones: Labels of the zones matched to them on the fine grid, in the same order.
        coarse_radius_m: Radius of the neck between the zones on the coarse grid; ``None`` when
            they do not touch there.
        fine_radius_m: The same on the fine grid.
        coarse_way_m: Narrowest neck on the widest way between the zones through any zones on the
            coarse grid; 0 when no way joins them. Never below ``coarse_radius_m``.
        fine_way_m: The same on the fine grid.
        coarse_range_m: Lowest and highest true radius that the coarse grid allows for that way;
            ``None`` when no bound is known (the field of a bare grid).
        fine_range_m: The same for the fine grid.
        limit_m: The largest change of the widest way with which both grids can be right, for a
            change within the rounding the smaller of the limits for the two directions;
            ``None`` when no bound is known on one of them. A pair that only one grid joins
            disagrees whatever the change.
        warning: The warning (rule 11) when the grids disagree, otherwise ``None``.
    """

    coarse_zones: tuple[int, int]
    fine_zones: tuple[int, int]
    coarse_radius_m: float | None
    fine_radius_m: float | None
    coarse_way_m: float
    fine_way_m: float
    coarse_range_m: tuple[float, float] | None
    fine_range_m: tuple[float, float] | None
    limit_m: float | None
    warning: RuleWarning | None = None

    @property
    def radius_change_m(self) -> float | None:
        """Radius of the neck on the fine grid minus the one on the coarse grid; ``None`` when
        only one grid has it."""
        if self.coarse_radius_m is None or self.fine_radius_m is None:
            return None
        return self.fine_radius_m - self.coarse_radius_m

    @property
    def way_change_m(self) -> float:
        """The widest way on the fine grid minus the one on the coarse grid."""
        return self.fine_way_m - self.coarse_way_m

    @property
    def converged(self) -> bool | None:
        """Whether both grids join the zones and the widest way changes by no more than its
        limit; ``None`` when both join them and there is no limit."""
        if min(self.coarse_way_m, self.fine_way_m) == 0.0:
            return False
        return None if self.limit_m is None else abs(self.way_change_m) <= self.limit_m

    def to_provenance(self) -> dict[str, Any]:
        """JSON-serializable record of the comparison."""
        ranges = {"coarse": self.coarse_range_m, "fine": self.fine_range_m}
        return {
            "zones": {"coarse": list(self.coarse_zones), "fine": list(self.fine_zones)},
            "neck_radius_m": {"coarse": self.coarse_radius_m, "fine": self.fine_radius_m},
            "radius_change_m": self.radius_change_m,
            "widest_way_m": {"coarse": self.coarse_way_m, "fine": self.fine_way_m},
            "widest_way_range_m": {
                grid: None if ends is None else list(ends) for grid, ends in ranges.items()
            },
            "widest_way_change_m": self.way_change_m,
            "limit_m": self.limit_m,
            "converged": self.converged,
        }


@dataclass(frozen=True, eq=False)
class HotSpotComparison:
    """Result of :func:`compare_hot_spots`.

    Attributes:
        coarse: Hot spots on the coarse grid (spacing h).
        fine: Hot spots on the fine grid (spacing h/2).
        coarse_reach_m: Reach of every coarse hot spot, in the order of the zone labels.
        fine_reach_m: Reach of every fine hot spot.
        matches: Matched pairs, in the order of the coarse zone labels.
        unmatched_coarse: Coarse hot spots without a match, in the order of the zone labels.
        unmatched_fine: Fine hot spots without a match, in the order of the zone labels.
        warnings: Warnings of the comparison (rule 11): the count change first, then the
            unmatched hot spots, coarse first, then the matches whose position did not
            converge, then the necks that did not converge and the number of those not checked.
            The warnings of the two analyses are not repeated here.
        necks: The matched hot spots whose zones have a neck on at least one grid: those of the
            coarse grid in the order of its analysis, then those that only the fine grid has.
    """

    coarse: HotSpotAnalysis
    fine: HotSpotAnalysis
    coarse_reach_m: tuple[float, ...]
    fine_reach_m: tuple[float, ...]
    matches: tuple[HotSpotMatch, ...]
    unmatched_coarse: tuple[UnmatchedHotSpot, ...]
    unmatched_fine: tuple[UnmatchedHotSpot, ...]
    warnings: tuple[RuleWarning, ...]
    necks: tuple[NeckComparison, ...] = ()

    @property
    def coarse_count(self) -> int:
        """Number of hot spots on the coarse grid."""
        return len(self.coarse.hot_spots)

    @property
    def fine_count(self) -> int:
        """Number of hot spots on the fine grid."""
        return len(self.fine.hot_spots)

    @property
    def count_change(self) -> int:
        """Fine count minus coarse count."""
        return self.fine_count - self.coarse_count

    @property
    def agrees(self) -> bool:
        """Whether neither the hot spots nor the necks are known to depend on the grid
        (:attr:`hot_spots_agree` and :attr:`necks_agree`)."""
        return self.hot_spots_agree and self.necks_agree

    @property
    def necks_agree(self) -> bool:
        """Whether no neck is known to depend on the grid (:attr:`NeckComparison.converged`). A
        neck without a limit does not count (:attr:`unchecked_neck_count`)."""
        return all(neck.converged is not False for neck in self.necks)

    @property
    def unchecked_neck_count(self) -> int:
        """Number of compared necks whose change has no limit to check it against."""
        return sum(neck.converged is None for neck in self.necks)

    @property
    def hot_spots_agree(self) -> bool:
        """Whether every hot spot of each grid is matched to one of the other and the
        position of every match converged (:attr:`HotSpotMatch.position_converged`)."""
        return (
            not self.unmatched_coarse
            and not self.unmatched_fine
            and all(m.position_converged for m in self.matches)
        )

    @property
    def has_warnings(self) -> bool:
        """Whether the comparison carries at least one warning."""
        return bool(self.warnings)

    @property
    def max_shift_m(self) -> float | None:
        """Largest position shift of a matched pair, ``None`` without a match."""
        return max((m.shift_m for m in self.matches), default=None)

    def to_provenance(self) -> dict[str, Any]:
        """JSON-serializable record of the comparison (without the two analyses)."""
        return {
            "name": HOT_SPOT_CONVERGENCE_NAME,
            "version": HOT_SPOT_CONVERGENCE_VERSION,
            "position_region_depth_diagonals": POSITION_REGION_DEPTH_DIAGONALS,
            "cell_reach_diagonals": CELL_REACH_DIAGONALS,
            "counts": {"coarse": self.coarse_count, "fine": self.fine_count},
            "reach_m": {"coarse": list(self.coarse_reach_m), "fine": list(self.fine_reach_m)},
            "matches": [m.to_provenance() for m in self.matches],
            "unmatched": {
                "coarse": [u.to_provenance() for u in self.unmatched_coarse],
                "fine": [u.to_provenance() for u in self.unmatched_fine],
            },
            "necks": [n.to_provenance() for n in self.necks],
            "agrees": self.agrees,
            "warnings": [warning_provenance(w) for w in self.warnings],
        }


def _positions(spots: tuple[HotSpot, ...]) -> np.ndarray[Any, np.dtype[np.float64]]:
    return np.array([spot.position_m for spot in spots], dtype=np.float64).reshape(-1, 3)


def _position_text(position_m: tuple[float, float, float]) -> str:
    return "(" + ", ".join(mm_text(v) for v in position_m) + ") mm"


def _unmatched(
    grid: GridName,
    spot: HotSpot,
    reach_m: float,
    distances: np.ndarray[Any, np.dtype[np.float64]],
    other_reach_m: tuple[float, ...],
) -> UnmatchedHotSpot:
    other: GridName = "fine" if grid == "coarse" else "coarse"
    nearest_zone: int | None = None
    nearest_distance: float | None = None
    nearest_tolerance: float | None = None
    if distances.size:
        j = int(np.argmin(distances))
        nearest_zone = j + 1
        nearest_distance = float(distances[j])
        nearest_tolerance = reach_m + other_reach_m[j]
    where = (
        f"hot spot {spot.zone} on the {grid} grid at {_position_text(spot.position_m)} "
        f"(inscribed radius {mm_text(spot.inscribed_radius_m)} mm)"
    )
    if nearest_distance is None or nearest_tolerance is None:
        why = f"the {other} grid has no hot spot"
    elif nearest_distance > nearest_tolerance:
        distance_text, tolerance_text = outside_limit_texts(
            m_to_mm(nearest_distance), m_to_mm(nearest_tolerance), side="above"
        )
        why = (
            f"the nearest hot spot on the {other} grid ({nearest_zone}) is "
            f"{distance_text} mm away, beyond the match tolerance of {tolerance_text} mm"
        )
    else:
        why = (
            f"every hot spot on the {other} grid within the match tolerance, the nearest "
            f"({nearest_zone}) {mm_text(nearest_distance)} mm away, is matched to another one, so "
            f"the {grid} grid has more hot spots here"
        )
    warning = RuleWarning(
        code=WarningCode.OUT_OF_RANGE,
        quantity=HOT_SPOT_UNMATCHED_QUANTITY,
        message=f"{where} has no match: {why}; the hot-spot set depends on the grid",
    )
    return UnmatchedHotSpot(
        grid=grid,
        zone=spot.zone,
        position_m=spot.position_m,
        inscribed_radius_m=spot.inscribed_radius_m,
        reach_m=reach_m,
        nearest_zone=nearest_zone,
        nearest_distance_m=nearest_distance,
        nearest_tolerance_m=nearest_tolerance,
        warning=warning,
    )


def _solid_box_m(
    analysis: HotSpotAnalysis,
) -> tuple[np.ndarray[Any, np.dtype[np.float64]], np.ndarray[Any, np.dtype[np.float64]]]:
    """Lower and upper corner of the box of the solid voxels (their faces, not centers)."""
    grid = analysis.field.grid
    occupied = np.argwhere(grid.mask)
    if occupied.size == 0:
        raise ValueError("compare_hot_spots needs grids with at least one solid voxel")
    spacing = np.asarray(grid.spacing_m, dtype=np.float64)
    origin = np.asarray(grid.origin_m, dtype=np.float64)
    return origin + occupied.min(axis=0) * spacing, origin + (occupied.max(axis=0) + 1) * spacing


def _check_pair(coarse: HotSpotAnalysis, fine: HotSpotAnalysis) -> None:
    """Raise unless the two analyses can be a coarse and a fine grid of one casting (module
    docstring, "Grids")."""
    for name, analysis in (("coarse", coarse), ("fine", fine)):
        if not isinstance(analysis, HotSpotAnalysis):
            raise TypeError(
                f"compare_hot_spots takes a HotSpotAnalysis as {name}, "
                f"got {type(analysis).__name__}"
            )
    coarse_spacing = coarse.field.grid.spacing_m
    fine_spacing = fine.field.grid.spacing_m
    pairs = list(zip(fine_spacing, coarse_spacing, strict=True))
    if any(f > c for f, c in pairs) or not any(f < c for f, c in pairs):
        raise ValueError(
            f"the fine grid (spacing {fine_spacing} m) must be finer than the coarse grid "
            f"(spacing {coarse_spacing} m): no longer voxel edge on any axis and a shorter "
            "one on at least one axis"
        )
    coarse_low, coarse_high = _solid_box_m(coarse)
    fine_low, fine_high = _solid_box_m(fine)
    if np.any(coarse_low > fine_high) or np.any(fine_low > coarse_high):
        raise ValueError(
            "the solid voxels of the two grids do not overlap, so they cannot be grids of the "
            f"same casting: coarse box {coarse_low.tolist()} to {coarse_high.tolist()} m, "
            f"fine box {fine_low.tolist()} to {fine_high.tolist()} m"
        )


def _match(
    distance: np.ndarray[Any, np.dtype[np.float64]],
    tolerance: np.ndarray[Any, np.dtype[np.float64]],
) -> list[tuple[int, int]]:
    """Pairs ``(i, j)`` within the tolerance, each index at most once, as many as possible and
    then with the smallest sum of distances (module docstring, "Matching")."""
    admissible = distance <= tolerance
    if not admissible.any():
        return []
    # An inadmissible pair costs more than all admissible distances together, so one more
    # admissible pair always lowers the total cost: the assignment first maximizes the
    # number of admissible pairs, then minimizes their total distance. The added 1 m only
    # keeps the cost above that sum when every admissible distance is 0; any positive
    # length would do.
    excluded = math.fsum(distance[admissible].tolist()) + 1.0
    cost = np.where(admissible, distance, excluded)
    from scipy.optimize import linear_sum_assignment

    rows, cols = linear_sum_assignment(cost)
    return sorted((int(i), int(j)) for i, j in zip(rows, cols, strict=True) if admissible[i, j])


def _position_rounding_m(analysis: HotSpotAnalysis) -> float:
    """Bound on the rounding error of the distance between two voxel centers."""
    grid = analysis.field.grid
    low = np.asarray(grid.origin_m)
    high = low + np.asarray(grid.shape) * np.asarray(grid.spacing_m)
    largest_m = float(np.maximum(np.abs(low), np.abs(high)).max())
    return POSITION_ROUNDING_EPS64 * float(np.finfo(np.float64).eps) * largest_m


def _position_warning(
    coarse_spot: HotSpot, fine_spot: HotSpot, shift_m: float, offset_m: float, limit_m: float
) -> RuleWarning | None:
    if offset_m <= limit_m:
        return None
    offset_text, limit_text = outside_limit_texts(m_to_mm(offset_m), m_to_mm(limit_m), side="above")
    return RuleWarning(
        code=WarningCode.OUT_OF_RANGE,
        quantity=HOT_SPOT_POSITION_OFFSET_QUANTITY,
        value=offset_m,
        valid_range=ValidityRange(min=0.0, max=limit_m, unit="m"),
        message=(
            f"hot spot {coarse_spot.zone} on the coarse grid at "
            f"{_position_text(coarse_spot.position_m)} is matched to hot spot "
            f"{fine_spot.zone} on the fine grid at {_position_text(fine_spot.position_m)} "
            f"({mm_text(shift_m)} mm away), but lies {offset_text} mm from the position region of "
            f"the fine hot spot, beyond the {limit_text} mm that the two voxel sizes allow; "
            "the position of the hot spot depends on the grid"
        ),
    )


def _way_range_m(field: DistanceField, way_m: float) -> tuple[float, float] | None:
    """Lowest and highest true radius of a widest way (module docstring, "Neck convergence")."""
    below_m, above_m = _neck_uncertainties_m(field, way_m, way_m)
    return None if below_m is None or above_m is None else (way_m - below_m, way_m + above_m)


def coordinate_rounding_m(field: DistanceField) -> float:
    """How much the rounding of the coordinates of a file to float32 can change a distance on this
    grid: on each axis half a unit in the last place for the surface and as much for the voxel
    centers, which are laid out from it."""
    grid = field.grid
    ends = zip(grid.origin_m, grid.shape, grid.spacing_m, strict=True)
    largest_m = max(max(abs(low), abs(low + n * step)) for low, n, step in ends)
    return math.sqrt(3.0) * FLOAT32_EPS * largest_m


def _way_limit_m(
    coarse: DistanceField, fine: DistanceField, coarse_way_m: float, fine_way_m: float
) -> float | None:
    """Largest change of the widest way with which both grids can be right (module docstring,
    "Neck convergence")."""
    coarse_below_m, coarse_above_m = _neck_uncertainties_m(coarse, coarse_way_m, coarse_way_m)
    fine_below_m, fine_above_m = _neck_uncertainties_m(fine, fine_way_m, fine_way_m)
    if coarse_below_m is None or coarse_above_m is None:
        return None
    if fine_below_m is None or fine_above_m is None:
        return None
    falls_m, rises_m = coarse_below_m + fine_above_m, fine_below_m + coarse_above_m
    rounding_m = coarse.rounding_rtol(coarse_way_m) * coarse_way_m
    rounding_m += fine.rounding_rtol(fine_way_m) * fine_way_m
    undirected_m = rounding_m + coordinate_rounding_m(coarse) + coordinate_rounding_m(fine)
    if abs(fine_way_m - coarse_way_m) <= undirected_m:
        return min(falls_m, rises_m) + rounding_m
    return (rises_m if fine_way_m > coarse_way_m else falls_m) + rounding_m


def _neck_warning(neck: NeckComparison) -> RuleWarning | None:
    if neck.converged is not False:
        return None
    (a, b), (c, d) = neck.coarse_zones, neck.fine_zones
    if min(neck.coarse_way_m, neck.fine_way_m) == 0.0:
        grid, other = ("fine", "coarse") if neck.coarse_way_m == 0.0 else ("coarse", "fine")
        radius_m = neck.fine_radius_m if grid == "fine" else neck.coarse_radius_m
        assert radius_m is not None  # only the grid that joins the zones can have the neck
        if grid == "fine":
            a, b, c, d = c, d, a, b
        return RuleWarning(
            code=WarningCode.OUT_OF_RANGE,
            quantity=NECK_UNMATCHED_QUANTITY,
            value=radius_m,
            message=(
                f"the neck between zones {a} and {b} on the {grid} grid "
                f"(radius {mm_text(radius_m)} mm) "
                f"does not exist on the {other} grid, and nothing else joins their hot spots there "
                f"(zones {c} and {d}); the necks depend on the grid"
            ),
        )
    assert neck.limit_m is not None  # without a limit the neck is unchecked
    change_m = abs(neck.way_change_m)
    change_text, limit_text = outside_limit_texts(
        m_to_mm(change_m), m_to_mm(neck.limit_m), side="above"
    )
    return RuleWarning(
        code=WarningCode.OUT_OF_RANGE,
        quantity=NECK_RADIUS_CHANGE_QUANTITY,
        value=change_m,
        valid_range=ValidityRange(min=0.0, max=neck.limit_m, unit="m"),
        message=(
            f"the narrowest neck on the widest way between zones {a} and {b} on the coarse grid "
            f"has a radius of {mm_text(neck.coarse_way_m)} mm, but "
            f"{mm_text(neck.fine_way_m)} mm on the fine "
            f"grid (zones {c} and {d}): the change of {change_text} mm is beyond the "
            f"{limit_text} mm that the two voxel sizes allow; the radius of the neck depends "
            "on the grid"
        ),
    )


def _compare_necks(
    coarse: HotSpotAnalysis, fine: HotSpotAnalysis, pairs: list[tuple[int, int]]
) -> tuple[NeckComparison, ...]:
    """The necks between matched hot spots on both grids (module docstring, "Neck convergence").
    ``pairs`` holds the indices of the matched hot spots, coarse and fine."""
    to_fine = dict(pairs)
    to_coarse = {j: i for i, j in pairs}

    def radii_m(
        analysis: HotSpotAnalysis, index: dict[int, int] | None
    ) -> dict[tuple[int, int], float]:
        """Radius of the necks by the indices of their coarse hot spots; ``index`` maps to them."""
        radii: dict[tuple[int, int], float] = {}
        for neck in analysis.connections:
            ends = [neck.zone_a - 1, neck.zone_b - 1]
            if index is not None:
                ends = [index.get(end, -1) for end in ends]
            if all(end in to_fine for end in ends):
                radii[(min(ends), max(ends))] = neck.neck_radius_m
        return radii

    coarse_radii, fine_radii = radii_m(coarse, None), radii_m(fine, to_coarse)
    between = list(coarse_radii | fine_radii)

    def ways_m(analysis: HotSpotAnalysis, ends: list[tuple[int, int]]) -> list[float]:
        """Widest way between every two hot spots of ``ends``, 0 without a way."""
        necks = [(n.zone_a - 1, n.zone_b - 1, n.neck_radius_m) for n in analysis.connections]
        # A neck of radius 0 between them is used only when there is no other way.
        necks += [(a, b, 0.0) for a, b in ends]
        return _widest_ways_m(necks, len(analysis.hot_spots))[len(analysis.connections) :]

    fine_between = [(to_fine[a], to_fine[b]) for a, b in between]
    result: list[NeckComparison] = []
    for (a, b), (c, d), coarse_way_m, fine_way_m in zip(
        between, fine_between, ways_m(coarse, between), ways_m(fine, fine_between), strict=True
    ):
        neck = NeckComparison(
            coarse_zones=(a + 1, b + 1),
            fine_zones=(c + 1, d + 1),
            coarse_radius_m=coarse_radii.get((a, b)),
            fine_radius_m=fine_radii.get((a, b)),
            coarse_way_m=coarse_way_m,
            fine_way_m=fine_way_m,
            coarse_range_m=_way_range_m(coarse.field, coarse_way_m),
            fine_range_m=_way_range_m(fine.field, fine_way_m),
            limit_m=_way_limit_m(coarse.field, fine.field, coarse_way_m, fine_way_m),
        )
        result.append(replace(neck, warning=_neck_warning(neck)))
    return tuple(result)


def compare_hot_spots(coarse: HotSpotAnalysis, fine: HotSpotAnalysis) -> HotSpotComparison:
    """Match the hot spots of two grids of the same casting (module docstring, "Matching")
    and check the positions of the pairs ("Position convergence") and the necks between them
    ("Neck convergence").

    Args:
        coarse: Hot spots on the grid with spacing h.
        fine: Hot spots on the grid with spacing h/2.

    Returns:
        The matched pairs, the unmatched hot spots of both grids, the necks and the warnings.

    Raises:
        TypeError: If an argument is not a
            :class:`~mrfoundry.analysis.hot_spots.HotSpotAnalysis`.
        ValueError: If the fine grid is not finer than the coarse one, or the solid voxels
            of the two grids do not overlap (module docstring, "Grids").
    """
    _check_pair(coarse, fine)
    coarse_regions = position_regions_m(coarse)
    fine_regions = position_regions_m(fine)
    coarse_reach = _reach_m(coarse, coarse_regions)
    fine_reach = _reach_m(fine, fine_regions)
    coarse_positions = _positions(coarse.hot_spots)
    fine_positions = _positions(fine.hot_spots)
    distance = np.linalg.norm(coarse_positions[:, None, :] - fine_positions[None, :, :], axis=-1)
    tolerance = np.add.outer(
        np.asarray(coarse_reach, dtype=np.float64), np.asarray(fine_reach, dtype=np.float64)
    ).reshape(distance.shape)
    pairs = _match(distance, tolerance)
    matched_coarse = {i for i, _ in pairs}
    matched_fine = {j for _, j in pairs}
    offset_limit = CELL_REACH_DIAGONALS * (_voxel_diagonal_m(coarse) + _voxel_diagonal_m(fine))
    # An offset that equals the limit is within it, whatever the rounding of the coordinates.
    offset_limit += max(_position_rounding_m(coarse), _position_rounding_m(fine))

    matches: list[HotSpotMatch] = []
    for i, j in pairs:
        coarse_spot = coarse.hot_spots[i]
        fine_spot = fine.hot_spots[j]
        shift = float(distance[i, j])
        offset = float(np.linalg.norm(fine_regions[j] - coarse_positions[i], axis=1).min())
        matches.append(
            HotSpotMatch(
                coarse_zone=coarse_spot.zone,
                fine_zone=fine_spot.zone,
                coarse_position_m=coarse_spot.position_m,
                fine_position_m=fine_spot.position_m,
                shift_m=shift,
                coarse_reach_m=coarse_reach[i],
                fine_reach_m=fine_reach[j],
                coarse_inscribed_radius_m=coarse_spot.inscribed_radius_m,
                fine_inscribed_radius_m=fine_spot.inscribed_radius_m,
                offset_m=offset,
                offset_limit_m=offset_limit,
                warning=_position_warning(coarse_spot, fine_spot, shift, offset, offset_limit),
            )
        )
    unmatched_coarse = tuple(
        _unmatched("coarse", spot, coarse_reach[i], distance[i], fine_reach)
        for i, spot in enumerate(coarse.hot_spots)
        if i not in matched_coarse
    )
    unmatched_fine = tuple(
        _unmatched("fine", spot, fine_reach[j], distance[:, j], coarse_reach)
        for j, spot in enumerate(fine.hot_spots)
        if j not in matched_fine
    )

    warnings: list[RuleWarning] = []
    coarse_count = len(coarse.hot_spots)
    fine_count = len(fine.hot_spots)
    if coarse_count != fine_count:
        warnings.append(
            RuleWarning(
                code=WarningCode.OUT_OF_RANGE,
                quantity=HOT_SPOT_COUNT_CHANGE_QUANTITY,
                value=float(fine_count - coarse_count),
                valid_range=ValidityRange(min=0.0, max=0.0, unit="1"),
                message=(
                    f"the number of hot spots changes from {coarse_count} on the coarse grid "
                    f"(voxel diagonal {mm_text(_voxel_diagonal_m(coarse))} mm) to {fine_count} on "
                    f"the fine grid (voxel diagonal {mm_text(_voxel_diagonal_m(fine))} mm); the "
                    "hot-spot set depends on the grid"
                ),
            )
        )
    warnings.extend(u.warning for u in unmatched_coarse)
    warnings.extend(u.warning for u in unmatched_fine)
    warnings.extend(m.warning for m in matches if m.warning is not None)
    necks = _compare_necks(coarse, fine, pairs)
    warnings.extend(n.warning for n in necks if n.warning is not None)
    unchecked = sum(neck.converged is None for neck in necks)
    if unchecked:
        warnings.append(
            RuleWarning(
                code=WarningCode.OUT_OF_RANGE,
                quantity=NECK_RADIUS_UNCHECKED_QUANTITY,
                value=float(unchecked),
                message=(
                    f"the change of the radius of {unchecked} of {len(necks)} necks between "
                    "the two grids was not checked: on at least one grid the distances were not "
                    "measured to the surface of the casting, so the uncertainty of the neck radius "
                    "is not known"
                ),
            )
        )
    return HotSpotComparison(
        coarse=coarse,
        fine=fine,
        coarse_reach_m=coarse_reach,
        fine_reach_m=fine_reach,
        matches=tuple(matches),
        unmatched_coarse=unmatched_coarse,
        unmatched_fine=unmatched_fine,
        warnings=tuple(warnings),
        necks=necks,
    )


def _required_voxels(warning: RuleWarning) -> float:
    """The required count of a thinnest-wall warning: the lower end of its range."""
    return warning.valid_range.min if warning.valid_range is not None else -math.inf


def _searched_below_m(analysis: DistanceAnalysis) -> float:
    """The thickness below which the grid of the analysis was searched for narrow places."""
    estimate = analysis.wall_estimate
    if estimate is None or analysis.thinnest_wall_m is None:
        return 0.0
    return estimate.thickness_m - WALL_ESTIMATE_UNCERTAINTY_VOXELS * estimate.spacing_m


def _same_width(one_m: float, other_m: float) -> bool:
    """Whether two narrow places are as wide as each other, within the tolerance of the search."""
    return abs(one_m - other_m) <= BALL_TOLERANCE * max(one_m, other_m)


def _repeated_wall_warnings(
    grid_warnings: tuple[RuleWarning, ...], hot_spot_warnings: tuple[RuleWarning, ...]
) -> list[RuleWarning]:
    """The copies of the thinnest-wall warning that :attr:`HotSpotConvergence.warnings`
    leaves out for one grid.

    A wall warning of the grid's analysis in the study and one of the hot spot analysis of
    the same grid with the same count report the same wall, so one of the two is left out.
    The copy with the larger required count stays; for the same required count, the hot
    spot analysis's, whose advice (a finer voxel spacing) fits this check, which takes no
    wall thickness.

    Args:
        grid_warnings: Warnings of the grid's analysis in the study.
        hot_spot_warnings: Warnings of the hot spot analysis of the same grid.
    """
    grid_walls = [w for w in grid_warnings if w.quantity == VOXELS_ACROSS_WALL_QUANTITY]
    hot_spot_walls = [w for w in hot_spot_warnings if w.quantity == VOXELS_ACROSS_WALL_QUANTITY]
    repeated: list[RuleWarning] = []
    for grid_wall in grid_walls:
        for hot_spot_wall in hot_spot_walls:
            if grid_wall.value != hot_spot_wall.value:
                continue
            if _required_voxels(hot_spot_wall) >= _required_voxels(grid_wall):
                repeated.append(grid_wall)
            else:
                repeated.append(hot_spot_wall)
    return repeated


@dataclass(frozen=True, eq=False)
class HotSpotConvergence:
    """Result of :func:`hot_spot_convergence`.

    Attributes:
        study: The distance-field study at h and h/2 (grids, fields, maximum and volume).
        comparison: The hot spots on both grids and their comparison.
        min_prominence_m: The prominence threshold given for both grids, or ``None`` when
            each grid used its default (:mod:`.hot_spots`, "Threshold").
    """

    study: ConvergenceStudy
    comparison: HotSpotComparison
    min_prominence_m: float | None = None

    @property
    def coarse(self) -> HotSpotAnalysis:
        """Hot spots on the grid with spacing h."""
        return self.comparison.coarse

    @property
    def fine(self) -> HotSpotAnalysis:
        """Hot spots on the grid with spacing h/2."""
        return self.comparison.fine

    @property
    def warnings(self) -> tuple[RuleWarning, ...]:
        """All warnings (rule 11): the study's, the hot spots' (coarse first), then the
        comparison's.

        The grid generation and the hot spot analysis of one grid both check the thinnest
        wall on the same field (:mod:`.hot_spots`, "Warnings"). When the study's analysis
        and the hot spot analysis of the same grid both carry the warning
        :data:`~mrfoundry.mesh.resolution.VOXELS_ACROSS_WALL_QUANTITY` with the same count,
        it is listed once for that grid. Their required counts may differ: the study's
        follows ``min_voxels_across_wall`` of :func:`hot_spot_convergence`, the hot spot
        analysis always requires :data:`~mrfoundry.mesh.resolution.MIN_VOXELS_ACROSS_WALL`.
        The copy with the larger required count stays, and for the same required count the
        hot spot analysis's, whose advice (a finer voxel spacing) fits this check. A wall
        warning with another count, or one that only one of the two carries, stays.
        :attr:`study`, :attr:`coarse` and :attr:`fine` keep their own warnings unchanged.
        """
        repeated = _repeated_wall_warnings(
            self.study.coarse.warnings, self.coarse.warnings
        ) + _repeated_wall_warnings(self.study.fine.warnings, self.fine.warnings)
        listed = self.study.warnings + self.coarse.warnings + self.fine.warnings
        return (
            tuple(w for w in listed if not any(w is left_out for left_out in repeated))
            + self.comparison.warnings
        )

    @property
    def grid_warnings(self) -> tuple[tuple[RuleWarning, ...], tuple[RuleWarning, ...]]:
        """The warnings of :attr:`warnings` about one grid: those at h and those at h/2."""
        coarse, fine = (
            tuple(
                w
                for w in grid + spots
                if not any(w is left_out for left_out in _repeated_wall_warnings(grid, spots))
            )
            for grid, spots in (
                (self.study.coarse.warnings, self.coarse.warnings),
                (self.study.fine.warnings, self.fine.warnings),
            )
        )
        return coarse, fine

    @property
    def doubtful_warnings(self) -> tuple[RuleWarning, ...]:
        """The warnings that make an agreement of the two grids doubtful (issue #2208).

        Those about the grid at h/2. What only the grid at h does not resolve is no doubt: the grid
        at h/2 resolves it and finds the same hot spots. The quantities of
        :data:`_NOT_ABOUT_EXISTENCE` are left out. So is a warning that the thinnest-wall estimate
        misses a thinner section or a narrow place, when the metal there has at least
        :data:`~mrfoundry.mesh.resolution.MIN_VOXELS_ACROSS_WALL` voxels across at h/2. That
        warning is about the estimate, and a riser sunk into a block often gives it. This does not
        show that no hot spot is missing: a grid at h/4 gave other hot spots in 4 of 42 made-up
        castings with only this warning, and in 8 of 115 that were confirmed without it.

        A low pin or rib is named from a height in voxels on
        (:data:`~mrfoundry.mesh.narrow_places.LEAST_HEIGHT_VOXELS`), so the grid at h/2 can name one
        that the grid at h leaves out. That one is left out here, too: it says nothing about the
        other hot spots.
        """
        _, fine = self.grid_warnings
        resolved_m = MIN_VOXELS_ACROSS_WALL * max(self.study.fine.grid.spacing_m)
        return tuple(
            w
            for w in fine
            if w.quantity not in _NOT_ABOUT_EXISTENCE
            and not (
                w.quantity in _ABOUT_THE_WALL_ESTIMATE
                and w.value is not None
                and (w.value >= resolved_m or self._only_low_at_h(w))
            )
        )

    def _only_low_at_h(self, warning: RuleWarning) -> bool:
        """Whether a narrow place at h/2 was left out at h for its small height alone.

        Both grids search the same surface, so the height is the only reason where the search at h
        covered that thickness. Each grid names only its narrowest low place. So one that only h
        names, too thin for the grid at h/2, can be hidden there by this one, which then stays.
        """
        if warning.quantity != NARROW_PLACE_QUANTITY or warning.value is None:
            return False
        coarse, fine = self.study.coarse, self.study.fine
        at_h, at_half = (
            [w.value for w in one.warnings if w.quantity == NARROW_PLACE_QUANTITY and w.value]
            for one in (coarse, fine)
        )
        resolved_m = MIN_VOXELS_ACROSS_WALL * max(fine.grid.spacing_m)
        hides_another = any(
            value < min(resolved_m, _searched_below_m(fine))
            and not any(_same_width(value, other) for other in at_half)
            for value in at_h
        )
        named = any(_same_width(warning.value, value) for value in at_h)
        # A place within the tolerance of the limit can be missed at h, whatever its height.
        surely_m = (1.0 - BALL_TOLERANCE) * _searched_below_m(coarse)
        return warning.value < surely_m and not named and not hides_another

    @property
    def is_confirmed(self) -> bool:
        """Whether the comparison finds no difference and nothing makes that doubtful.

        Two grids can agree and both be wrong: a hot spot that neither of them resolves is
        missing on both, and then only a warning tells (issue #2208). So
        :attr:`HotSpotComparison.agrees` alone does not show that the hot spots have converged. A
        neck without a limit does not count here either (:attr:`HotSpotComparison.necks_agree`).
        """
        return (
            self.comparison.agrees
            and not self.doubtful_warnings
            and not self.study.comparison_warnings
        )

    @property
    def has_warnings(self) -> bool:
        """Whether any part of the study carries a warning."""
        return bool(self.warnings)

    def to_provenance(self) -> dict[str, Any]:
        """JSON-serializable record of both grids, both hot-spot sets and the comparison."""
        return {
            "requested_spacing_m": list(self.study.requested_spacing_m),
            "refinement_factor": REFINEMENT_FACTOR,
            "hot_spot_method": {"name": HOT_SPOT_METHOD, "version": HOT_SPOT_METHOD_VERSION},
            "min_prominence_m": self.min_prominence_m,
            "study": self.study.to_provenance(),
            "hot_spots": {
                "coarse": self.coarse.to_provenance(),
                "fine": self.fine.to_provenance(),
            },
            "comparison": self.comparison.to_provenance(),
        }


def hot_spot_convergence(
    surface_mesh: SurfaceMesh,
    spacing_m: float | tuple[float, float, float],
    *,
    alignment: Alignment = DEFAULT_ALIGNMENT,
    min_prominence_m: float | None = None,
    min_voxels_across_wall: float | None = None,
    parallel: int = 1,
    check_cancelled: Callable[[], None] | None = None,
) -> HotSpotConvergence:
    """Find the hot spots at spacing h and h/2 and compare the two sets (module docstring).

    Args:
        surface_mesh: Watertight surface mesh in meters.
        spacing_m: Coarse voxel spacing h, one value or one per axis.
        alignment: Grid placement used for both grids.
        min_prominence_m: Prominence threshold for both grids; ``None`` uses the default of
            each grid (one voxel diagonal of that grid), so a hot spot whose prominence lies
            between the two defaults is found only on the fine grid. Any real number is
            used and recorded as the ``float`` it converts to.
        min_voxels_across_wall: Required voxels across the thinnest wall (see
            :func:`~mrfoundry.analysis.convergence.convergence_study`).
        parallel: Number of threads of the exact distance to the surface and, in making the grids,
            of the checks of narrow gaps and the search for thin places, at least 1. The distance
            transform does not use it (:data:`~mrfoundry.mesh.resolution.EDT_THREADS`).
        check_cancelled: Called before each grid, before the hot spots of each grid and before
            the comparison; raises to stop.

    Returns:
        The study with the comparison of the hot spots.

    Raises:
        ValueError: For an invalid spacing or threshold, for any error of the grid
            generator, or when the grid at h/2 is not finer than the one at h on any axis (a
            casting smaller than the spacing; module docstring, "Grids").
        TypeError: If ``min_prominence_m`` is not a real number (a ``bool`` is not one), or
            for an argument :func:`~mrfoundry.analysis.convergence.convergence_study` refuses
            by its type.
    """
    if min_prominence_m is not None:
        # Issue #1662: the provenance records the float, not an np.float32 or a Fraction.
        threshold_m = real_number_as_float(min_prominence_m, "min_prominence_m")
        if not (math.isfinite(threshold_m) and threshold_m >= 0.0):
            raise ValueError(f"min_prominence_m must be finite and >= 0, got {min_prominence_m}")
        min_prominence_m = threshold_m
    study = convergence_study(
        surface_mesh,
        spacing_m,
        alignment=alignment,
        min_voxels_across_wall=min_voxels_across_wall,
        parallel=parallel,
        # Hot spots come from the values at the voxel centers alone.
        search_radius=False,
        volume_fractions=False,
        check_cancelled=check_cancelled,
    )
    if check_cancelled is not None:
        check_cancelled()
    coarse = find_hot_spots(study.coarse.field, min_prominence_m=min_prominence_m)
    if check_cancelled is not None:
        check_cancelled()
    fine = find_hot_spots(study.fine.field, min_prominence_m=min_prominence_m)
    if check_cancelled is not None:
        check_cancelled()
    return HotSpotConvergence(
        study=study,
        comparison=compare_hot_spots(coarse, fine),
        min_prominence_m=min_prominence_m,
    )
