"""Do the hot spots of the geometry freeze last in the simulation? (ADR 0014)

The geometric analysis (:mod:`mrfoundry.analysis.hot_spots`) takes the places farthest from the
casting surface as the last to freeze. A solidification run calculates where metal freezes last
(:mod:`mrfoundry.solid.liquid_regions`). :func:`check_hot_spots` compares the two for one casting
and reports where they disagree::

    six, corners = LiquidRegions(), LiquidRegions(connectivity=26, name="liquid_regions_26")
    run = run_solidification(..., observers=[six, corners])
    check = check_hot_spots(find_hot_spots(field), run.result, [six.result, corners.result])

Neither side is the truth. The geometry knows no chill, no hot sand and no material; the run is
as good as its grid and its properties. Agreement is no sign of a sound casting.

The same casting
----------------

The two grids may differ, but both must be in the coordinates of the model, in meters. Results of
different castings are refused: the cells that are solid on one grid and not on the other must
not form a body thicker than the grids leave open, that is, one that holds a sphere with a radius
of the sum of the two voxel diagonals, or of one diagonal when the cells of the two grids
coincide. Castings that share no cell are refused too. Any other difference is not noticed: on two
grids, walls of up to about six cells can be missing in one of them. Metal of risers and gating
that the hot-spot grid does not have is allowed.

The same place
--------------

**Where the hot spot is.** The geometry gives a point or, in a plate or a bar, a whole middle plane
or axis on which it prefers no place. A hot spot is *extended* when its reach
(:func:`~mrfoundry.analysis.hot_spot_convergence.position_reach_m`) goes beyond its inscribed
sphere and beyond :data:`COMPACT_REACH_DIAGONALS`. Its place is then
its position region (:func:`~mrfoundry.analysis.hot_spot_convergence.position_regions_m`).
Otherwise it is the middle of the cells that share the highest value. The reported position is
only one of them, and in a cube with an even number of cells it lies half a cell to one side.

**Where metal froze last.** Of the last cells of a region, those that were solid last by
``solidification_time_s``, to within one time step. So it does not matter how many cells were left
at the last labeling.

The distance is that between the nearest two points of the two. They can be a pair when it is at
most the **tolerance**: the larger of

* :data:`RADIUS_SHARE` = half of the inscribed radius ``R`` of the hot spot. In a plate that is
  halfway from the middle plane to the surface.
* half the sum of the two voxel diagonals. Each position is a voxel center, and the true place can
  be half a diagonal away from it.

The position region of an extended hot spot already goes one diagonal of the hot-spot grid below
the peak, so that diagonal is taken off: the tolerance is the larger of ``R / 2`` less that diagonal
and half a diagonal of the run.

This is a choice of the comparison and not a physical limit. :attr:`HotSpotCheck.sensitivity`
gives the numbers of pairs for half and for twice the tolerance too, and every distance is in the
result. Where the grids and not the half radius decide, the result says so: for a pair with
:attr:`HotSpotPair.limited_by_grid`, for a miss with :attr:`Circumstance.RESOLUTION`. A near miss
can still be real; a finer grid shows it.

Each hot spot and each region is in one pair at most: as many pairs as possible, and among those
the smallest sum of distances. On an extended hot spot metal often freezes last at several places;
all but one of them are left over, with :attr:`Circumstance.EXTENDED` and
:attr:`Circumstance.PARTNER_TAKEN`.

What a pair is worth
--------------------

A pair says something only where metal could have frozen last elsewhere. ``covered_share`` is the
share of the feeding zone that lies within the tolerance: how much of the metal would have been a
pair. A pair is **tested** (:attr:`HotSpotPair.tested`) when the hot spot is not extended, no more
than :data:`MAX_COVERED_SHARE` is covered, and the size of the cells does not decide that it is a
pair. On an extended hot spot a pair at best shows that the metal froze last deep in the wall. It
says nothing about the place along it, which a chill at one edge can move far.

So there are three verdicts (:class:`Verdict`). What the cells or the labeling decide is neither
agreement nor disagreement.

Order
-----

A larger hot spot should freeze later. For every two pairs the order by inscribed radius is
compared with the order by freezing time. Two radii that differ by no more than a voxel diagonal
of the hot-spot grid, or two regions that may have frozen at the same time as far as the
labelings show, give no order; such pairs are counted as undecided.

What is left over
-----------------

Every hot spot and every region without a partner is in the result, however small, with the
nearest candidate and the **circumstances** found there (:class:`Circumstance`). These are facts
about the feeding zone of the hot spot, or the zone that holds the region. They can explain a
disagreement, but nothing shows that they caused it. The list can be empty for a real disagreement:
that a thick section heats the thin one next to it, for example, is not in it.

Half a casting
--------------

Hot spots found on a model that is cut at a plane of symmetry have the cut face for a cooling
surface. Where a feeding zone touches it, the radius and the modulus can be too small and the place
can be wrong, even when both sides agree. One warning names these hot spots, whatever the verdict.
It does not say that the cut causes a disagreement: the whole casting can have the same one.

Connectivity
------------

ADR 0014 leaves open whether the liquid is connected over faces (6) or corners too (26). Give the
regions with both, and the comparison is made with each.
:attr:`HotSpotCheckResult.connectivity_matters` says whether the findings differ: which hot spots
have a partner, what is left over and where, the order, and the numbers for the other tolerances.
Another distance alone is no difference.

Metal that melted again
-----------------------

Metal that froze and melted again has a later region too, so at least one of the two can be left
over (:attr:`Circumstance.MELTED_AGAIN`). When only some of the last cells of a region melted again,
the others were solid for good and the region is compared like every other one.

When all of them did (:attr:`Circumstance.ALL_MELTED_AGAIN`), the metal froze for good later. Such a
region gets a partner only where no other one is left. Its pair is not tested and gives no order,
and left over it is no disagreement.
"""

from __future__ import annotations

import itertools
import math
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from enum import StrEnum
from typing import Any, Final

import numpy as np
from numpy.typing import NDArray

from mrfoundry.analysis.edt_field import distance_field_m
from mrfoundry.analysis.hot_spot_convergence import position_reach_m, position_regions_m
from mrfoundry.analysis.hot_spots import (
    HOT_SPOT_METHOD,
    HOT_SPOT_METHOD_VERSION,
    HotSpotAnalysis,
)
from mrfoundry.core.validity import RuleWarning, WarningCode
from mrfoundry.mesh import MaterialCategory, MaterialDomain, VoxelGrid
from mrfoundry.solid import (
    LiquidRegion,
    LiquidRegionsResult,
    Side,
    SolidificationResult,
    SymmetryPlane,
)
from mrfoundry.solid.liquid_regions import LIQUID_REGIONS_VERSION

type _Bools = NDArray[np.bool_]
type _Ints = NDArray[np.int64]
type _Floats = NDArray[np.float64]

HOT_SPOT_CHECK_NAME: Final = "mrfoundry.workflow.hot_spot_check"
HOT_SPOT_CHECK_VERSION: Final = "2"
"""Version of the comparison. Raise it when the same inputs give another result. Version 2 warns
about cut faces."""

RADIUS_SHARE: Final = 0.5
"""Tolerance as a share of the inscribed radius (module docstring, "The same place")."""

CELL_REACH_DIAGONALS: Final = 0.5
"""Largest distance from a voxel center to a point of its voxel, in voxel diagonals."""

COMPACT_REACH_DIAGONALS: Final = 3.5
"""Reach up to which a hot spot is a point, in voxel diagonals of its grid.

A numerical choice from a measurement: of 600 cubes of 4 to 31 cells, turned at random, half of them
on cells of 1:1:2, the largest reach was 3.3. Sharper bodies, such as a tetrahedron, can go beyond
it. They then count as extended, and a pair there is not tested."""

MAX_COVERED_SHARE: Final = 0.5
"""Largest ``covered_share`` of a tested pair: beyond it, a place taken at random in the zone would
more likely be a pair than not. A choice of the comparison."""

SAME_GRID_RTOL: Final = 1e-6
"""Largest difference of two grids with the same cells, as a share of a cell: rounding only."""

OPPOSITE_EDGES: Final = (2.0, 1.0, 0.0)
"""Where metal opposite to a middle of sand is looked for: beyond the distance of the nearest metal
by so many cell edges. With an even number of cells across a hole no cell is in its middle, and for
those beside it the other side is up to two cells farther away."""

TOLERANCE_SCALES: Final = (0.5, 1.0, 2.0)
"""Multiples of the tolerance for which the numbers of pairs are given."""

UNMATCHED_HOT_SPOTS_QUANTITY: Final = "hot_spots_without_last_to_freeze_region"
UNMATCHED_REGIONS_QUANTITY: Final = "last_to_freeze_regions_without_hot_spot"
ORDER_QUANTITY: Final = "hot_spot_order_conflicts"
CONNECTIVITY_QUANTITY: Final = "hot_spot_check_connectivity"
UNTESTED_QUANTITY: Final = "hot_spot_check_untested_pairs"
NOT_SOLID_QUANTITY: Final = "hot_spot_check_regions_not_solid"
MELTED_AGAIN_QUANTITY: Final = "hot_spot_check_regions_melted_again"
CUT_FACE_QUANTITY: Final = "hot_spot_check_zones_at_cut_face"


class Verdict(StrEnum):
    """Result of one comparison (module docstring, "What a pair is worth")."""

    AGREES = "agrees"
    """Every hot spot and every region has a partner, every pair is tested, and no two pairs are
    in the wrong order."""
    DISAGREES = "disagrees"
    """A hot spot or a region has no partner within the tolerance and what the grids leave open, and
    the run could show one; or two pairs are in the wrong order."""
    UNDECIDED = "undecided"
    """Anything else: a pair that is not tested, a miss that a finer grid could turn into a pair,
    two regions at one hot spot or two hot spots at one region, a region that melted again as a
    whole, metal that was not solid at the end, or regions labeled too seldom."""


class Circumstance(StrEnum):
    """Something at a place that can explain a disagreement (module docstring)."""

    CHILL = "chill"
    """The feeding zone touches a chill, which moves the last metal away from it."""
    THIN_SAND = "thin_sand"
    """Sand between the zone and metal opposite is thinner than the inscribed diameter of the
    zone, so both heat it. The comparison with the diameter is a scale, not a physical limit."""
    SLEEVE = "sleeve"
    """The zone touches a sleeve."""
    RISER = "riser"
    """The zone touches a riser, or the region holds riser cells."""
    GATING = "gating"
    """The zone touches gating, or the region holds gating cells."""
    RESOLUTION = "resolution"
    """A candidate misses the tolerance by no more than the grids can tell apart."""
    EXTENDED = "extended"
    """The hot spot, or the nearest one to the region, is a middle plane or an axis and not a
    point (module docstring, "The same place")."""
    NONE_IN_ZONE = "none_in_zone"
    """No region had a cell in the zone of the hot spot at its last labeling: the metal of the zone
    was solid before that of other places."""
    NOT_SEPARATED = "not_separated"
    """At its last labeling a region held cells of the zone, but other cells of the region were
    solid later. With labelings far apart (``every_steps``) the zone can have had a last-to-freeze
    region of its own that was not seen."""
    MELTED_AGAIN = "melted_again"
    """Last cells of the region melted again later."""
    ALL_MELTED_AGAIN = "all_melted_again"
    """All of them did, so the metal froze for good later than the region says."""
    PARTNER_TAKEN = "partner_taken"
    """A candidate within the tolerance is paired with another hot spot or region."""
    NOT_SOLID_AT_END = "not_solid_at_end"
    """The run ended while metal was not solid, so regions are missing."""


@dataclass(frozen=True)
class ZoneSurroundings:
    """What touches the metal of one feeding zone, on the grid of the run.

    Attributes:
        chill_area_m2: area of the cell faces between the zone and chills.
        sleeve_area_m2: the same for sleeves.
        riser_area_m2: the same for risers.
        gating_area_m2: the same for gating.
        sand_gap_m: thinnest sand between the zone and metal opposite,
            of another body or of the same one (a slot, a core), to within about a voxel diagonal
            (:func:`_sand_gaps`); ``None`` if there is none. A shallow recess and a gap that widens
            fast are not found, and a chill beside the middle of the sand counts as sand.
    """

    chill_area_m2: float
    sleeve_area_m2: float
    riser_area_m2: float
    gating_area_m2: float
    sand_gap_m: float | None


@dataclass(frozen=True)
class HotSpotPair:
    """A hot spot and the region that froze last at the same place.

    Attributes:
        zone: label of the hot spot.
        region: number of the region in its :class:`~mrfoundry.solid.LiquidRegionsResult`.
        distance_m: distance of the two (module docstring, "The same place").
        farthest_m: from the hot spot to the farthest of the cells of the region that
            were solid last. Far beyond the tolerance, the region is much larger than the
            place it shares with the hot spot.
        tolerance_m: the largest distance of a pair with this hot spot.
        inscribed_radius_m: size of the hot spot.
        seen_s: the last time the region was labeled not solid.
        solid_by_s: the time by which it was solid.
        extended: whether the hot spot is a plane or an axis and not a point.
        limited_by_grid: whether these two are a pair only because of the size of the cells: the
            tolerance is that of the grids, or the distance is below it by less than that.
        covered_share: share of the feeding zone within the tolerance, from 0 to 1.
        circumstances: what touches the zone, and :attr:`Circumstance.ALL_MELTED_AGAIN` for the
            region.
    """

    zone: int
    region: int
    distance_m: float
    farthest_m: float
    tolerance_m: float
    inscribed_radius_m: float
    seen_s: float
    solid_by_s: float
    extended: bool
    limited_by_grid: bool
    covered_share: float
    circumstances: tuple[Circumstance, ...]

    @property
    def tested(self) -> bool:
        """Whether metal could well have frozen last at a place that is no pair, on any grid, and
        the metal of the region was solid for good."""
        return not (
            self.extended
            or self.limited_by_grid
            or self.covered_share > MAX_COVERED_SHARE
            or Circumstance.ALL_MELTED_AGAIN in self.circumstances
        )


@dataclass(frozen=True)
class UnmatchedHotSpot:
    """A hot spot where no region froze last.

    Attributes:
        zone: its label.
        position_m: its position.
        inscribed_radius_m: its size.
        tolerance_m: the largest distance of a pair with it.
        nearest_region: number of the nearest region, ``None`` without any.
        nearest_distance_m: distance to it.
        circumstances: what was found there.
        surroundings: what touches its zone.
    """

    zone: int
    position_m: tuple[float, float, float]
    inscribed_radius_m: float
    tolerance_m: float
    nearest_region: int | None
    nearest_distance_m: float | None
    circumstances: tuple[Circumstance, ...]
    surroundings: ZoneSurroundings


@dataclass(frozen=True)
class UnmatchedRegion:
    """A region that froze last where the geometry has no hot spot.

    Attributes:
        region: its number. The next four are those of its cells at the last labeling
            (:class:`~mrfoundry.solid.liquid_regions.LastToFreeze`), of which only those solid last
            count for the distance.
        centroid_m: centroid of its last cells.
        cell_count: number of these cells. One or two can be an effect of the grid.
        volume_m3: their volume.
        solid_by_s: the time by which they were solid.
        zone: the feeding zone that holds most of them; ``None`` outside of the casting of the
            hot-spot grid, for example in a riser.
        nearest_zone: label of the nearest hot spot.
        nearest_distance_m: distance to it.
        circumstances: what was found there.
        surroundings: what touches ``zone``, ``None`` without one.
    """

    region: int
    centroid_m: tuple[float, float, float]
    cell_count: int
    volume_m3: float
    solid_by_s: float
    zone: int | None
    nearest_zone: int
    nearest_distance_m: float
    circumstances: tuple[Circumstance, ...]
    surroundings: ZoneSurroundings | None


@dataclass(frozen=True)
class Sensitivity:
    """The numbers of pairs for another tolerance.

    Attributes:
        scale: multiple of the tolerance.
        pairs: number of pairs.
        hot_spots_left: number of hot spots without a region.
        regions_left: number of regions without a hot spot.
    """

    scale: float
    pairs: int
    hot_spots_left: int
    regions_left: int


@dataclass(frozen=True)
class HotSpotCheck:
    """The comparison with one connectivity.

    Attributes:
        connectivity: 6 or 26.
        pairs: in the order of the hot spots.
        unmatched_hot_spots: in the order of the hot spots.
        unmatched_regions: in the order of the regions.
        order_conflicts: pairs of hot spot labels, the larger one first, where the larger one
            froze earlier.
        order_agreements: number of such pairs in the expected order.
        order_undecided: number of pairs without an order.
        sensitivity: the result for :data:`TOLERANCE_SCALES`.
        regions_not_solid: number of regions that were not solid when the run ended.
        verdict: what follows from all this.
    """

    connectivity: int
    pairs: tuple[HotSpotPair, ...]
    unmatched_hot_spots: tuple[UnmatchedHotSpot, ...]
    unmatched_regions: tuple[UnmatchedRegion, ...]
    order_conflicts: tuple[tuple[int, int], ...]
    order_agreements: int
    order_undecided: int
    sensitivity: tuple[Sensitivity, ...]
    regions_not_solid: int
    verdict: Verdict


@dataclass(frozen=True)
class HotSpotCheckResult:
    """Result of :func:`check_hot_spots`.

    Attributes:
        checks: one comparison for each connectivity given, in that order.
        connectivity_matters: whether they differ; ``None`` when only one was given.
        warnings: what disagrees, and hot spots at a cut face (rule 11). The warnings of the two
            results are not repeated.
        provenance: JSON-serializable record of the method and its inputs.
    """

    checks: tuple[HotSpotCheck, ...]
    connectivity_matters: bool | None
    warnings: tuple[RuleWarning, ...]
    provenance: dict[str, Any]

    @property
    def has_warnings(self) -> bool:
        """Whether there is at least one warning."""
        return bool(self.warnings)

    def to_provenance(self) -> dict[str, Any]:
        """JSON-serializable record of the method, the inputs and the results."""
        return {
            **self.provenance,
            "checks": [_plain(asdict(check)) for check in self.checks],
            "connectivity_matters": self.connectivity_matters,
            "warnings": [
                {
                    "code": warning.code.value,
                    "quantity": warning.quantity,
                    "value": warning.value,
                    "message": warning.message,
                }
                for warning in self.warnings
            ],
        }


def _plain(value: Any) -> Any:
    """``value`` as strict JSON has it: lists for tuples and text for enumerations."""
    if isinstance(value, dict):
        return {key: _plain(item) for key, item in value.items()}
    if isinstance(value, tuple | list):
        return [_plain(item) for item in value]
    return value.value if isinstance(value, StrEnum) else value


@dataclass(frozen=True, eq=False)
class _Case:
    """The two results on common terms."""

    analysis: HotSpotAnalysis
    domain: MaterialDomain
    places_m: list[_Floats]
    """The points of each hot spot (module docstring, "The same place")."""
    extended: _Bools
    tolerance_m: _Floats
    covered_share: _Floats
    grid_limit_m: float
    zones: NDArray[np.int32]
    """Feeding zone of every cell of the run, 0 where there is none (:func:`_zones_on`)."""
    solid_s: _Floats
    """When each cell of the run was solid for good, NaN for never."""
    slack_s: float
    """One time step: the times of the cells are rounded."""
    surroundings: tuple[ZoneSurroundings, ...]


def check_hot_spots(
    analysis: HotSpotAnalysis,
    run: SolidificationResult,
    regions: Sequence[LiquidRegionsResult],
) -> HotSpotCheckResult:
    """Compare the hot spots of a casting with where it froze last (module docstring).

    Args:
        analysis: hot spots of the casting.
        run: a solidification run of the same casting.
        regions: the liquid regions of that run, once for each connectivity to compare.

    Raises:
        TypeError: for an argument of another type.
        ValueError: when the two are not of the same casting, ``regions`` is empty, holds one
            connectivity twice, was labeled at different steps or is not of ``run``.
    """
    if not isinstance(analysis, HotSpotAnalysis):
        raise TypeError(f"analysis must be a HotSpotAnalysis, not {type(analysis).__name__}")
    if not isinstance(run, SolidificationResult):
        raise TypeError(f"run must be a SolidificationResult, not {type(run).__name__}")
    _check_regions(run, regions)
    planes = _symmetry_planes(run)
    _check_same_casting(analysis, run.domain, planes)

    grid = analysis.field.grid
    grid_limit_m = CELL_REACH_DIAGONALS * (
        _diagonal_m(grid.spacing_m) + _diagonal_m(run.domain.spacing_m)
    )
    radii = np.array([spot.inscribed_radius_m for spot in analysis.hot_spots])
    # A distance equal to the tolerance is within it, whatever the rounding of the radius.
    rounding = np.array([analysis.field.rounding_rtol(radius) for radius in radii.tolist()])
    compact_m = np.maximum(radii, COMPACT_REACH_DIAGONALS * _diagonal_m(grid.spacing_m))
    extended = np.array(position_reach_m(analysis)) > compact_m
    half_radius_m = RADIUS_SHARE * radii
    tolerance_m = (1.0 + rounding) * np.where(
        extended,
        np.maximum(
            half_radius_m - _diagonal_m(grid.spacing_m),
            CELL_REACH_DIAGONALS * _diagonal_m(run.domain.spacing_m),
        ),
        np.maximum(half_radius_m, grid_limit_m),
    )
    places_m = _places_m(analysis, extended)
    zones = _zones_on(run.domain, analysis, max(grid_limit_m, *run.domain.spacing_m))
    case = _Case(
        analysis=analysis,
        domain=run.domain,
        places_m=places_m,
        extended=extended,
        tolerance_m=tolerance_m,
        covered_share=_covered_shares(analysis, places_m, tolerance_m),
        grid_limit_m=grid_limit_m,
        zones=zones,
        surroundings=_surroundings(run.domain, zones, len(analysis.hot_spots)),
        solid_s=run.solidification_time_s.reshape(-1),
        slack_s=run.time_step.time_step_s,
    )
    checks = tuple(_compare(case, given) for given in regions)
    matters = None if len(checks) == 1 else len({_outcome(check) for check in checks}) > 1
    return HotSpotCheckResult(
        checks=checks,
        connectivity_matters=matters,
        warnings=(
            *_warnings(checks, matters),
            *_cut_warnings(_cut_zones(run.domain, grid, zones, planes)),
        ),
        provenance={
            "name": HOT_SPOT_CHECK_NAME,
            "version": HOT_SPOT_CHECK_VERSION,
            "radius_share": RADIUS_SHARE,
            "cell_reach_diagonals": CELL_REACH_DIAGONALS,
            "compact_reach_diagonals": COMPACT_REACH_DIAGONALS,
            "max_covered_share": MAX_COVERED_SHARE,
            "same_grid_rtol": SAME_GRID_RTOL,
            "opposite_edges": list(OPPOSITE_EDGES),
            "tolerance_scales": list(TOLERANCE_SCALES),
            "connectivity": [given.connectivity for given in regions],
            "every_steps": [given.every_steps for given in regions],
            "liquid_regions_version": LIQUID_REGIONS_VERSION,
            "hot_spot_method": HOT_SPOT_METHOD,
            "hot_spot_method_version": HOT_SPOT_METHOD_VERSION,
            "min_prominence_m": analysis.min_prominence_m,
            "distance_reference": analysis.field.reference.value,
            "hot_spot_grid_mask_sha256": grid.mask_sha256,
            "hot_spot_grid_origin_m": list(grid.origin_m),
            "hot_spot_grid_spacing_m": list(grid.spacing_m),
            "run_material_ids_sha256": run.domain.material_ids_sha256,
            "run_origin_m": list(run.domain.origin_m),
            "run_spacing_m": list(run.domain.spacing_m),
            "run": dict(run.provenance),
        },
    )


def _places_m(analysis: HotSpotAnalysis, extended: _Bools) -> list[_Floats]:
    """The points of each hot spot: its position region, or the middle of its highest cells."""
    grid = analysis.field.grid
    places = []
    for spot, centers_m, whole in zip(
        analysis.hot_spots, position_regions_m(analysis), extended.tolist(), strict=True
    ):
        if whole:
            places.append(centers_m)
            continue
        index = np.floor((centers_m - np.asarray(grid.origin_m)) / np.asarray(grid.spacing_m))
        values_m = analysis.field.values_m[tuple(index.astype(np.int64).T)]
        radius_m = spot.inscribed_radius_m
        highest = values_m >= radius_m * (1.0 - analysis.field.rounding_rtol(radius_m))
        places.append(centers_m[highest].mean(axis=0, keepdims=True))
    return places


def _covered_shares(
    analysis: HotSpotAnalysis, places_m: list[_Floats], tolerance_m: _Floats
) -> _Floats:
    """The share of the cells of each zone within the tolerance of its hot spot."""
    from scipy import ndimage  # heavy: keep it off the import path

    grid = analysis.field.grid
    shares = []
    for spot, box, place_m, limit_m in zip(
        analysis.hot_spots,
        ndimage.find_objects(analysis.zones),
        places_m,
        tolerance_m.tolist(),
        strict=True,
    ):
        cells = np.argwhere(analysis.zones[box] == spot.zone) + [part.start for part in box]
        centers_m = np.asarray(grid.origin_m) + (cells + 0.5) * np.asarray(grid.spacing_m)
        shares.append(float(np.mean(_away_m(place_m, centers_m) <= limit_m)))
    return np.array(shares)


def _away_m(place_m: _Floats, points_m: _Floats) -> _Floats:
    """From every point to the nearest one of the place."""
    if len(place_m) == 1:
        return np.asarray(np.linalg.norm(points_m - place_m[0], axis=1), dtype=np.float64)
    from scipy.spatial import cKDTree  # heavy: keep it off the import path

    return np.asarray(cKDTree(place_m).query(points_m)[0], dtype=np.float64)


def _diagonal_m(spacing_m: tuple[float, float, float]) -> float:
    return math.hypot(*spacing_m)


def _check_regions(run: SolidificationResult, regions: Sequence[LiquidRegionsResult]) -> None:
    if not regions:
        raise ValueError("regions must hold the liquid regions of the run at least once")
    for given in regions:
        if not isinstance(given, LiquidRegionsResult):
            raise TypeError(f"regions must hold LiquidRegionsResult, not {type(given).__name__}")
    found = [given.connectivity for given in regions]
    if len(set(found)) != len(found):
        raise ValueError(f"every connectivity must be given once, got {found}")
    if len({given.every_steps for given in regions}) > 1:
        raise ValueError(
            "the liquid regions must be labeled at the same steps, or they differ for that reason "
            f"too: every_steps is {[given.every_steps for given in regions]}"
        )
    for given in regions:
        reason = _why_of_another_run(run, given)
        if reason is not None:
            raise ValueError(
                f"the liquid regions with connectivity {given.connectivity} are not those of the "
                f"run: {reason}"
            )


def _why_of_another_run(run: SolidificationResult, given: LiquidRegionsResult) -> str | None:
    """What of ``given`` cannot be from ``run``, ``None`` if nothing is."""
    if given.end_time_s != run.end_time_s:
        return f"they end at {given.end_time_s:g} s and the run at {run.end_time_s:g} s"
    solid_s = run.solidification_time_s.reshape(-1)
    slack_s = run.time_step.time_step_s  # the times of the cells are rounded
    late: list[_Ints] = []
    for region in _solid_regions(given):
        last = region.last_to_freeze
        assert last is not None
        if int(last.cells[-1]) >= solid_s.size:
            return f"region {region.number} has cells outside of its grid"
        times = solid_s[last.cells]
        if np.any(times < last.seen_s - slack_s):
            return (
                f"region {region.number} was not solid at {last.seen_s:g} s, but one of its last "
                f"cells was solid for good at {np.nanmin(times):g} s"
            )
        late.append(last.cells[_melted_again(times, last.solid_by_s + slack_s)])
    count = np.unique(np.concatenate(late)).size if late else 0
    if count > run.remelted_cells:
        return (
            f"{count} last cells were solid later than their regions, and only "
            f"{run.remelted_cells} cells of the run melted again"
        )
    return None


def _melted_again(solid_s: _Floats, solid_by_s: float) -> _Bools:
    """Which of these cells were solid for good after ``solid_by_s``, or never."""
    return ~(solid_s <= solid_by_s)


def _solid_regions(given: LiquidRegionsResult) -> list[LiquidRegion]:
    return [region for region in given.regions if region.last_to_freeze is not None]


def _symmetry_planes(run: SolidificationResult) -> list[Side]:
    """The sides of the box that the run records as planes of symmetry."""
    given = run.provenance.get("outer", {}).get("sides", {})
    return [side for side in Side if given.get(side.value) == SymmetryPlane().to_provenance()]


def _axis_of(side: Side) -> tuple[int, bool]:
    """The axis of a side of the box, and whether it is the upper side."""
    return "xyz".index(side.value[0]), side.value.endswith("max")


def _goes_on_beyond(grid: VoxelGrid, domain: MaterialDomain, side: Side) -> bool:
    """Whether the metal of ``grid`` goes on beyond this side of the box by more than a cell."""
    axis, upper = _axis_of(side)
    cells = np.flatnonzero(np.moveaxis(grid.mask, axis, 0).any(axis=(1, 2)))
    centers_m = grid.origin_m[axis] + (cells + 0.5) * grid.spacing_m[axis]
    low_m = domain.origin_m[axis]
    high_m = low_m + domain.shape[axis] * domain.spacing_m[axis]
    beyond_m = centers_m[-1] - high_m if upper else low_m - centers_m[0]
    return bool(beyond_m > grid.spacing_m[axis])


def _cut_zones(
    domain: MaterialDomain, grid: VoxelGrid, zones: NDArray[np.int32], planes: list[Side]
) -> dict[Side, set[int]]:
    """The zones at each plane of symmetry where the metal of the hot spots ends."""
    found = {}
    for side in planes:
        axis, upper = _axis_of(side)
        touching = set(np.take(zones, -1 if upper else 0, axis=axis).ravel().tolist()) - {0}
        if touching and not _goes_on_beyond(grid, domain, side):
            found[side] = touching
    return found


def _check_same_casting(
    analysis: HotSpotAnalysis, domain: MaterialDomain, planes: list[Side]
) -> None:
    grid = analysis.field.grid
    metal = domain.mask_of(*(c for c in MaterialCategory if c.is_metal))
    casting = domain.mask_of(MaterialCategory.CASTING)
    if not casting.any():
        raise ValueError("the run has no cells of a casting")
    limit_m = _diagonal_m(domain.spacing_m)
    if not _cells_coincide(grid, domain):
        limit_m += _diagonal_m(grid.spacing_m)
    shared = _values_at(domain, grid, grid.mask)
    if not np.any(casting & shared):
        raise ValueError(
            "the hot spots and the run are not of the same casting in the same coordinates in "
            "meters: they share no metal"
        )
    only_here = grid.mask & ~_values_at(grid, domain, metal)
    only_there = casting & ~shared
    for own, only, where in (
        (grid, only_here, "the hot spots and not in the run"),
        (domain, only_there, "the run and not in the grid of the hot spots"),
    ):
        if not only.any():
            continue
        # A layer of cells outside the array is outside the difference as well.
        difference = VoxelGrid(np.pad(only, 1), own.origin_m, own.spacing_m)
        thick_m = distance_field_m(difference).max_m
        if thick_m > limit_m:
            cut = [side.value for side in planes if _goes_on_beyond(grid, domain, side)]
            if cut:
                raise ValueError(
                    f"the run is cut at a plane of symmetry ({', '.join(cut)}) and the hot spots "
                    "are of metal on both sides of it: compare them with a run of the whole casting"
                )
            raise ValueError(
                "the hot spots and the run are not of the same casting in the same coordinates in "
                f"meters: metal that is in {where} holds a sphere with a radius of {thick_m:.3g} "
                f"m, and the two grids explain no more than {limit_m:.3g} m"
            )


def _cells_coincide(one: VoxelGrid | MaterialDomain, other: VoxelGrid | MaterialDomain) -> bool:
    """Whether the cells of both are the same boxes, where both have cells."""
    if not np.allclose(one.spacing_m, other.spacing_m, rtol=SAME_GRID_RTOL, atol=0.0):
        return False
    offset = (np.asarray(one.origin_m) - np.asarray(other.origin_m)) / np.asarray(one.spacing_m)
    return bool(np.all(np.abs(offset - np.round(offset)) <= SAME_GRID_RTOL))


def _cells_at(
    of: VoxelGrid | MaterialDomain, at: VoxelGrid | MaterialDomain
) -> tuple[list[_Ints], list[_Bools]]:
    """For each axis, the index on ``at`` of every cell center of ``of`` and if there is one."""
    index: list[_Ints] = []
    inside: list[_Bools] = []
    for axis in range(3):
        centers = of.origin_m[axis] + (np.arange(of.shape[axis]) + 0.5) * of.spacing_m[axis]
        cell = np.floor((centers - at.origin_m[axis]) / at.spacing_m[axis]).astype(np.int64)
        inside.append((cell >= 0) & (cell < at.shape[axis]))
        index.append(np.clip(cell, 0, at.shape[axis] - 1))
    return index, inside


def _values_at[T: np.generic](
    of: VoxelGrid | MaterialDomain, at: VoxelGrid | MaterialDomain, values: NDArray[T]
) -> NDArray[T]:
    """``values`` of the grid ``at`` at the cell centers of ``of``; zero outside of it."""
    index, inside = _cells_at(of, at)
    found = values[np.ix_(*index)]
    for axis, there in enumerate(inside):
        np.moveaxis(found, axis, 0)[~there] = values.dtype.type(0)
    return found


def _zones_on(
    domain: MaterialDomain, analysis: HotSpotAnalysis, limit_m: float
) -> NDArray[np.int32]:
    """The feeding zone of every metal cell of the run.

    A casting cell whose center is just outside of the metal of the hot-spot grid has the zone of
    the nearest cell that has one, within ``limit_m``. Such cells are the skin of the casting on
    two grids that do not line up, and it is the skin that touches the mold.
    """
    zones = _values_at(domain, analysis.field.grid, analysis.zones)
    zones[~domain.mask_of(*(c for c in MaterialCategory if c.is_metal))] = 0
    casting = domain.mask_of(MaterialCategory.CASTING)
    if not np.any(casting & (zones == 0)):
        return zones
    from scipy import ndimage  # heavy: keep it off the import path

    box = ndimage.find_objects(casting.astype(np.uint8))[0]
    inner = zones[box]
    away_m, nearest = ndimage.distance_transform_edt(
        ~(casting[box] & (inner > 0)), sampling=domain.spacing_m, return_indices=True
    )
    skin = casting[box] & (inner == 0) & (away_m <= limit_m)
    inner[skin] = inner[tuple(axis[skin] for axis in nearest)]
    return zones


def _surroundings(
    domain: MaterialDomain, zones: NDArray[np.int32], count: int
) -> tuple[ZoneSurroundings, ...]:
    """What touches each zone, by the faces of the cells of the run."""
    area_m2: dict[MaterialCategory, _Floats] = {}
    for category in (
        MaterialCategory.CHILL,
        MaterialCategory.SLEEVE,
        MaterialCategory.RISER,
        MaterialCategory.GATING,
    ):
        area_m2[category] = np.zeros(count + 1)
        cells = domain.mask_of(category)
        if not cells.any():
            continue
        for axis in range(3):
            face_m2 = math.prod(domain.spacing_m) / domain.spacing_m[axis]
            for way in (slice(None), slice(None, None, -1)):
                zone = np.moveaxis(zones, axis, 0)[way]
                other = np.moveaxis(cells, axis, 0)[way]
                # A riser cell can lie in a zone, when the hot-spot grid holds the riser.
                faces = other[1:] & ~other[:-1] & (zone[:-1] > 0)
                area_m2[category] += face_m2 * np.bincount(zone[:-1][faces], minlength=count + 1)
    gap_m = _sand_gaps(domain, zones, count)
    return tuple(
        ZoneSurroundings(
            chill_area_m2=float(area_m2[MaterialCategory.CHILL][label]),
            sleeve_area_m2=float(area_m2[MaterialCategory.SLEEVE][label]),
            riser_area_m2=float(area_m2[MaterialCategory.RISER][label]),
            gating_area_m2=float(area_m2[MaterialCategory.GATING][label]),
            sand_gap_m=float(gap_m[label]) if math.isfinite(gap_m[label]) else None,
        )
        for label in range(1, count + 1)
    )


def _sand_gaps(domain: MaterialDomain, zones: NDArray[np.int32], count: int) -> _Floats:
    """The thinnest sand between each zone and metal opposite, infinite without any.

    A sand cell is in the middle of a gap when there is metal as far away on the other side as the
    nearest metal is on this side. Near the edge of a round hole that also happens, where the hole
    ends in a row of a few cells. There the sand gets wider to one side and ends on the other. So
    a middle also needs, for each neighbor cell farther from metal than itself, that the neighbor
    opposite to it is not nearer: the sand is even, or is narrowest right there, as between two
    round bodies.

    Only sand in the middle counts: a chill there separates the two, one beside the middle does not.
    The narrow end of a pocket or of a groove can still count as a gap of one or two cells.
    """
    from scipy import ndimage  # heavy: keep it off the import path

    gap_m = np.full(count + 1, math.inf)
    all_metal = domain.mask_of(*(c for c in MaterialCategory if c.is_metal))
    box = ndimage.find_objects(all_metal.astype(np.uint8))[0]
    metal, zone = all_metal[box], zones[box]
    middle = np.argwhere(domain.mask_of(MaterialCategory.SAND)[box])
    if not len(middle):
        return gap_m
    spacing_m = np.asarray(domain.spacing_m)
    to_metal_m, near = ndimage.distance_transform_edt(
        ~metal, sampling=domain.spacing_m, return_indices=True
    )
    this = np.stack([axis[tuple(middle.T)] for axis in near], axis=1)
    away_m = to_metal_m[tuple(middle.T)]
    way = middle - this
    # The edge of a cell in the direction of the gap: centers are that much farther apart.
    edge_m = np.linalg.norm(way * spacing_m**2, axis=1) / away_m
    other = np.zeros_like(this)
    across_m = np.full(len(middle), math.inf)
    for edges in OPPOSITE_EDGES:
        there = middle + np.floor(way * (1.0 + edges * edge_m / away_m)[:, None] + 0.5).astype(int)
        inside = np.all((there >= 0) & (there < metal.shape), axis=1)
        hit = np.zeros(len(middle), dtype=bool)
        hit[inside] = metal[tuple(there[inside].T)]
        other[hit] = there[hit]
        apart_m = np.linalg.norm((there[hit] - this[hit]) * spacing_m, axis=1)
        across_m[hit] = apart_m - edge_m[hit]
    found = np.isfinite(across_m)
    middle, this, other = middle[found], this[found], other[found]
    across_m, away_m = across_m[found], away_m[found]
    padded_m = np.pad(to_metal_m, 1, mode="edge")
    even = np.ones(len(middle), dtype=bool)
    for step in itertools.product((-1, 0, 1), repeat=3):
        one_m = padded_m[tuple((middle + 1 + np.array(step)).T)]
        opposite_m = padded_m[tuple((middle + 1 - np.array(step)).T)]
        rounding = SAME_GRID_RTOL * away_m
        even &= (one_m <= away_m + rounding) | (opposite_m >= away_m - rounding)
    for side in (this, other):
        np.minimum.at(gap_m, zone[tuple(side[even].T)], across_m[even])
    return gap_m


def _last_cells(case: _Case, region: LiquidRegion) -> _Ints:
    """The cells of ``region`` that were solid last, to within a time step."""
    last = region.last_to_freeze
    assert last is not None
    times = case.solid_s[last.cells]
    # The first freezing of a cell that melted again is not known.
    known = ~_melted_again(times, last.solid_by_s + case.slack_s)
    if not known.any():
        return last.cells
    return last.cells[known & (times >= times[known].max() - case.slack_s)]


def _distances_m(case: _Case, solid: list[LiquidRegion]) -> tuple[_Floats, _Floats]:
    """From each hot spot (row) to the nearest and the farthest last cell of each region."""
    if not solid:
        return np.empty((len(case.places_m), 0)), np.empty((len(case.places_m), 0))
    cells = [_last_cells(case, region) for region in solid]
    index = np.stack(np.unravel_index(np.concatenate(cells), case.domain.shape), axis=1)
    centers_m = np.asarray(case.domain.origin_m) + (index + 0.5) * np.asarray(case.domain.spacing_m)
    first = np.cumsum([0, *(c.size for c in cells[:-1])])
    nearest, farthest = [], []
    for place_m in case.places_m:
        away_m = _away_m(place_m, centers_m)
        nearest.append(np.minimum.reduceat(away_m, first))
        farthest.append(np.maximum.reduceat(away_m, first))
    return np.array(nearest), np.array(farthest)


def _match(
    distance_m: _Floats, tolerance_m: _Floats, melted: _Bools | None = None
) -> list[tuple[int, int]]:
    """Pairs within the tolerance: as many as possible, then as few as possible with a region
    (column) that ``melted`` again as a whole, then the smallest sum of distances."""
    allowed = distance_m <= tolerance_m[:, None]
    if not allowed.any():
        return []
    from scipy.optimize import linear_sum_assignment  # heavy: keep it off the import path

    # A region that melted costs more than all allowed distances together. The added 1 m only keeps
    # that true when these are all 0. One more pair always lowers the cost, because a pair that is
    # not allowed costs more than all others together, even if all their regions melted.
    more_m = math.fsum(distance_m[allowed].tolist()) + 1.0
    refused = (min(distance_m.shape) + 1) * more_m
    cost = distance_m if melted is None else distance_m + more_m * melted
    rows, columns = linear_sum_assignment(np.where(allowed, cost, refused))
    return [(int(i), int(j)) for i, j in zip(rows, columns, strict=True) if allowed[i, j]]


def _compare(case: _Case, given: LiquidRegionsResult) -> HotSpotCheck:
    solid = _solid_regions(given)
    open_count = sum(region.end is None for region in given.regions)
    distance_m, farthest_m = _distances_m(case, solid)
    spots = case.analysis.hot_spots
    melted = np.array([_all_melted_again(case, region) for region in solid], dtype=np.bool_)
    found = _match(distance_m, case.tolerance_m, melted)
    pairs = tuple(
        _pair(case, i, solid[j], float(distance_m[i, j]), float(farthest_m[i, j])) for i, j in found
    )
    spots_left = sorted(set(range(len(spots))) - {i for i, _ in found})
    regions_left = sorted(set(range(len(solid))) - {j for _, j in found})
    zone_of = [_zone_of(case, region) for region in solid]
    labeled = _zones_held(case, [_cells_at_last_labeling(region) for region in solid])
    last = _zones_held(case, [_last_cells(case, region) for region in solid])
    unmatched_regions = tuple(
        _unmatched_region(case, solid[j], distance_m[:, j], zone_of[j], open_count > 0)
        for j in regions_left
    )
    unmatched_spots = tuple(
        _unmatched_hot_spot(case, i, solid, distance_m[i], labeled, last, open_count > 0)
        for i in spots_left
    )
    conflicts, agreements, undecided = _order(
        pairs, _diagonal_m(case.analysis.field.grid.spacing_m)
    )
    return HotSpotCheck(
        connectivity=given.connectivity,
        pairs=pairs,
        unmatched_hot_spots=unmatched_spots,
        unmatched_regions=unmatched_regions,
        order_conflicts=conflicts,
        order_agreements=agreements,
        order_undecided=undecided,
        sensitivity=tuple(
            Sensitivity(scale, count, len(spots) - count, len(solid) - count)
            for scale in TOLERANCE_SCALES
            for count in [len(_match(distance_m, scale * case.tolerance_m, melted))]
        ),
        regions_not_solid=open_count,
        verdict=_verdict(pairs, unmatched_spots, unmatched_regions, bool(conflicts), open_count),
    )


def _verdict(
    pairs: tuple[HotSpotPair, ...],
    unmatched_spots: tuple[UnmatchedHotSpot, ...],
    unmatched_regions: tuple[UnmatchedRegion, ...],
    conflicts: bool,
    open_count: int,
) -> Verdict:
    near = {Circumstance.RESOLUTION, Circumstance.PARTNER_TAKEN}
    undecided = near | {Circumstance.ALL_MELTED_AGAIN}
    unseen = near | {Circumstance.NOT_SOLID_AT_END, Circumstance.NOT_SEPARATED}
    if (
        conflicts
        or any(undecided.isdisjoint(left.circumstances) for left in unmatched_regions)
        or any(unseen.isdisjoint(left.circumstances) for left in unmatched_spots)
    ):
        return Verdict.DISAGREES
    if open_count or unmatched_spots or unmatched_regions or not all(pair.tested for pair in pairs):
        return Verdict.UNDECIDED
    return Verdict.AGREES


def _cells_at_last_labeling(region: LiquidRegion) -> _Ints:
    assert region.last_to_freeze is not None
    return region.last_to_freeze.cells


def _zones_held(case: _Case, cells: list[_Ints]) -> set[int]:
    """The zones that hold any of these cells."""
    if not cells:
        return set()
    return set(np.unique(case.zones.reshape(-1)[np.concatenate(cells)]).tolist()) - {0}


def _pair(
    case: _Case, index: int, region: LiquidRegion, distance_m: float, farthest_m: float
) -> HotSpotPair:
    spot = case.analysis.hot_spots[index]
    tolerance_m = float(case.tolerance_m[index])
    last = region.last_to_freeze
    assert last is not None
    return HotSpotPair(
        zone=spot.zone,
        region=region.number,
        distance_m=distance_m,
        farthest_m=farthest_m,
        tolerance_m=tolerance_m,
        inscribed_radius_m=spot.inscribed_radius_m,
        seen_s=last.seen_s,
        solid_by_s=last.solid_by_s,
        extended=bool(case.extended[index]),
        limited_by_grid=RADIUS_SHARE * spot.inscribed_radius_m <= case.grid_limit_m
        or distance_m > tolerance_m - case.grid_limit_m,
        covered_share=float(case.covered_share[index]),
        circumstances=(
            *_around(case, spot.zone),
            *([Circumstance.ALL_MELTED_AGAIN] if _all_melted_again(case, region) else []),
        ),
    )


def _all_melted_again(case: _Case, region: LiquidRegion) -> bool:
    """Whether no last cell of the region was solid for good when the region was."""
    last = region.last_to_freeze
    assert last is not None
    return bool(np.all(_melted_again(case.solid_s[last.cells], last.solid_by_s + case.slack_s)))


def _zone_of(case: _Case, region: LiquidRegion) -> int | None:
    """The zone that holds most of the last cells; the lower label when two hold as many."""
    assert region.last_to_freeze is not None
    held = np.bincount(case.zones.reshape(-1)[region.last_to_freeze.cells])
    held[0] = 0
    return int(np.argmax(held)) if held.any() else None


def _order(
    pairs: tuple[HotSpotPair, ...], same_radius_m: float
) -> tuple[tuple[tuple[int, int], ...], int, int]:
    conflicts: list[tuple[int, int]] = []
    agreements = undecided = 0
    for one, other in itertools.combinations(pairs, 2):
        large, small = (
            (one, other) if one.inscribed_radius_m >= other.inscribed_radius_m else (other, one)
        )
        melted = any(Circumstance.ALL_MELTED_AGAIN in pair.circumstances for pair in (one, other))
        if melted or large.inscribed_radius_m - small.inscribed_radius_m <= same_radius_m:
            undecided += 1
        elif large.seen_s >= small.solid_by_s:
            agreements += 1
        elif small.seen_s >= large.solid_by_s:
            conflicts.append((large.zone, small.zone))
        else:
            undecided += 1
    return tuple(conflicts), agreements, undecided


def _around(case: _Case, zone: int) -> list[Circumstance]:
    """The circumstances that follow from what touches the zone."""
    around = case.surroundings[zone - 1]
    diameter_m = 2.0 * case.analysis.hot_spots[zone - 1].inscribed_radius_m
    return [
        circumstance
        for circumstance, holds in (
            (Circumstance.CHILL, around.chill_area_m2 > 0.0),
            (
                Circumstance.THIN_SAND,
                around.sand_gap_m is not None and around.sand_gap_m < diameter_m,
            ),
            (Circumstance.SLEEVE, around.sleeve_area_m2 > 0.0),
            (Circumstance.RISER, around.riser_area_m2 > 0.0),
            (Circumstance.GATING, around.gating_area_m2 > 0.0),
        )
        if holds
    ]


def _near_miss(case: _Case, tolerance_m: _Floats, distance_m: _Floats) -> bool:
    """Whether the voxels decide that some of these are no pair."""
    beyond_m = distance_m - tolerance_m
    return bool(np.any((beyond_m > 0.0) & (beyond_m <= case.grid_limit_m)))


def _unmatched_hot_spot(
    case: _Case,
    index: int,
    solid: list[LiquidRegion],
    distance_m: _Floats,
    labeled: set[int],
    last: set[int],
    metal_left: bool,
) -> UnmatchedHotSpot:
    spot = case.analysis.hot_spots[index]
    tolerance_m = float(case.tolerance_m[index])
    nearest = int(np.argmin(distance_m)) if solid else None
    nearest_m = math.inf if nearest is None else float(distance_m[nearest])
    circumstances = _around(case, spot.zone)
    if _near_miss(case, case.tolerance_m[index], distance_m):
        circumstances.append(Circumstance.RESOLUTION)
    if case.extended[index]:
        circumstances.append(Circumstance.EXTENDED)
    if metal_left:
        circumstances.append(Circumstance.NOT_SOLID_AT_END)
    elif spot.zone not in labeled:
        circumstances.append(Circumstance.NONE_IN_ZONE)
    elif spot.zone not in last:
        circumstances.append(Circumstance.NOT_SEPARATED)
    if nearest_m <= tolerance_m:
        circumstances.append(Circumstance.PARTNER_TAKEN)
    return UnmatchedHotSpot(
        zone=spot.zone,
        position_m=spot.position_m,
        inscribed_radius_m=spot.inscribed_radius_m,
        tolerance_m=tolerance_m,
        nearest_region=None if nearest is None else solid[nearest].number,
        nearest_distance_m=None if nearest is None else nearest_m,
        circumstances=tuple(circumstances),
        surroundings=case.surroundings[index],
    )


def _unmatched_region(
    case: _Case, region: LiquidRegion, distance_m: _Floats, zone: int | None, metal_left: bool
) -> UnmatchedRegion:
    last = region.last_to_freeze
    assert last is not None
    nearest = int(np.argmin(distance_m))
    circumstances = [] if zone is None else _around(case, zone)
    held = case.domain.material_ids.reshape(-1)[last.cells]
    for category, circumstance in (
        (MaterialCategory.RISER, Circumstance.RISER),
        (MaterialCategory.GATING, Circumstance.GATING),
    ):
        ids = [e.material_id for e in case.domain.table.entries if e.category is category]
        if circumstance not in circumstances and np.isin(held, ids).any():
            circumstances.append(circumstance)
    if _near_miss(case, case.tolerance_m, distance_m):
        circumstances.append(Circumstance.RESOLUTION)
    if case.extended[nearest]:
        circumstances.append(Circumstance.EXTENDED)
    if np.any(_melted_again(case.solid_s[last.cells], last.solid_by_s + case.slack_s)):
        circumstances.append(Circumstance.MELTED_AGAIN)
    if _all_melted_again(case, region):
        circumstances.append(Circumstance.ALL_MELTED_AGAIN)
    if np.any(distance_m <= case.tolerance_m):
        circumstances.append(Circumstance.PARTNER_TAKEN)
    if metal_left:
        circumstances.append(Circumstance.NOT_SOLID_AT_END)
    return UnmatchedRegion(
        region=region.number,
        centroid_m=last.centroid_m,
        cell_count=last.cell_count,
        volume_m3=last.volume_m3,
        solid_by_s=last.solid_by_s,
        zone=zone,
        nearest_zone=case.analysis.hot_spots[nearest].zone,
        nearest_distance_m=float(distance_m[nearest]),
        circumstances=tuple(circumstances),
        surroundings=None if zone is None else case.surroundings[zone - 1],
    )


def _outcome(check: HotSpotCheck) -> tuple[Any, ...]:
    """What the comparison found, without the numbers of the regions and the distances (module
    docstring, "Connectivity")."""
    return (
        tuple(pair.zone for pair in check.pairs),
        tuple(sorted((left.zone or 0, left.nearest_zone) for left in check.unmatched_regions)),
        check.order_conflicts,
        check.order_agreements,
        check.sensitivity,
        check.verdict,
    )


def _warnings(checks: tuple[HotSpotCheck, ...], matters: bool | None) -> tuple[RuleWarning, ...]:
    warnings: list[RuleWarning] = []

    for check in checks:
        of = f"(liquid regions with connectivity {check.connectivity})"
        if check.unmatched_hot_spots:
            labels = ", ".join(str(left.zone) for left in check.unmatched_hot_spots)
            warnings.append(
                RuleWarning(
                    code=WarningCode.OUT_OF_RANGE,
                    quantity=UNMATCHED_HOT_SPOTS_QUANTITY,
                    value=float(len(check.unmatched_hot_spots)),
                    message=(
                        f"no metal froze last at hot spot {labels} {of}: the geometry and the "
                        "simulation disagree there"
                    ),
                )
            )
        melted = Circumstance.ALL_MELTED_AGAIN
        away = sum(melted not in left.circumstances for left in check.unmatched_regions)
        if away:
            warnings.append(
                RuleWarning(
                    code=WarningCode.OUT_OF_RANGE,
                    quantity=UNMATCHED_REGIONS_QUANTITY,
                    value=float(away),
                    message=(
                        f"{away} region(s) froze last away from every hot spot "
                        f"{of}: the geometry and the simulation disagree there"
                    ),
                )
            )
        if check.order_conflicts:
            text = ", ".join(f"{large} before {small}" for large, small in check.order_conflicts)
            warnings.append(
                RuleWarning(
                    code=WarningCode.OUT_OF_RANGE,
                    quantity=ORDER_QUANTITY,
                    value=float(len(check.order_conflicts)),
                    message=(
                        f"the larger hot spot froze earlier than the smaller one {of}: {text}"
                    ),
                )
            )
        untested = [str(pair.zone) for pair in check.pairs if not pair.tested]
        if untested:
            warnings.append(
                RuleWarning(
                    code=WarningCode.OUT_OF_RANGE,
                    quantity=UNTESTED_QUANTITY,
                    value=float(len(untested)),
                    message=(
                        f"the pair at hot spot {', '.join(untested)} {of} is no proof: the "
                        "geometry gives a plane or an axis there, most of the metal is within the "
                        "tolerance, the size of the cells decides that it is a pair, or the metal "
                        "melted again"
                    ),
                )
            )
        again = len(check.unmatched_regions) - away
        again += sum(melted in pair.circumstances for pair in check.pairs)
        if again:
            warnings.append(
                RuleWarning(
                    code=WarningCode.OUT_OF_RANGE,
                    quantity=MELTED_AGAIN_QUANTITY,
                    value=float(again),
                    message=(
                        f"{again} region(s) melted again as a whole {of}: their metal was solid "
                        "for good only later or not at all, so they do not show where metal "
                        "froze last"
                    ),
                )
            )
        if check.regions_not_solid:
            warnings.append(
                RuleWarning(
                    code=WarningCode.OUT_OF_RANGE,
                    quantity=NOT_SOLID_QUANTITY,
                    value=float(check.regions_not_solid),
                    message=(
                        f"{check.regions_not_solid} region(s) were not solid when the run ended "
                        f"{of}: where they freeze last is not known"
                    ),
                )
            )
    if matters:
        warnings.append(
            RuleWarning(
                code=WarningCode.OUT_OF_RANGE,
                quantity=CONNECTIVITY_QUANTITY,
                value=None,
                message=(
                    "the comparison depends on whether liquid cells that touch only at an edge or "
                    "a corner are connected"
                ),
            )
        )
    return tuple(warnings)


def _cut_warnings(cut_zones: dict[Side, set[int]]) -> tuple[RuleWarning, ...]:
    """The hot spots whose zone touches a cut face, whatever the comparison says."""
    if not cut_zones:
        return ()
    zones = sorted(set().union(*cut_zones.values()))
    return (
        RuleWarning(
            code=WarningCode.OUT_OF_RANGE,
            quantity=CUT_FACE_QUANTITY,
            value=float(len(zones)),
            message=(
                f"the casting is cut at a plane of symmetry ({', '.join(cut_zones)}), and the "
                "geometric analysis takes the cut face for a cooling surface. The feeding zone of "
                f"hot spot {', '.join(map(str, zones))} touches it, so the radius and the modulus "
                "there can be too small and the place can be wrong. Compare the hot spots of the "
                "whole casting with a simulation of the whole casting"
            ),
        ),
    )
