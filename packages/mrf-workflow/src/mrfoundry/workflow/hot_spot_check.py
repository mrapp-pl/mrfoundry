"""Do the hot spots of the geometry freeze last in the simulation? (ADR 0014)

The geometric analysis (:mod:`mrfoundry.analysis.hot_spots`) takes the places farthest from the
casting surface as the last to freeze. A solidification run calculates where metal freezes last
(:mod:`mrfoundry.solid.liquid_regions`). :func:`check_hot_spots` compares the two for one casting
and reports where they disagree::

    six, corners = LiquidRegions(), LiquidRegions(connectivity=26, name="liquid_regions_26")
    run = simulate_solidification(..., observers=[six, corners])
    check = check_hot_spots(find_hot_spots(field), run, [six.result, corners.result])

Neither side is the truth. The geometry knows no chill, no hot sand and no material; the run is
as good as its grid and its properties. Agreement is no sign of a sound casting.

The same casting
----------------

The two grids may differ, but both must be in the coordinates of the model, in meters. Results of
different castings are refused: the cells that are solid on one grid and not on the other must
not form a body thicker than the grids leave open, that is, one that holds a sphere with a radius
of the sum of the two voxel diagonals. A smaller difference between two castings is not noticed.
Metal of risers and gating that the hot-spot grid does not have is allowed.

The same place
--------------

The distance of a hot spot and a region is that from the reported position of the hot spot to
the nearest center of a last-to-freeze cell. They can be a pair when it is at most the
**tolerance**: the larger of

* :data:`RADIUS_SHARE` = half of the inscribed radius ``R`` of the hot spot. A point at a distance
  ``d <= R / 2`` from the center of the inscribed sphere is at least ``R - d >= d`` away from the
  surface: it is not nearer to the surface than to the hot spot. So the metal there belongs to
  the middle of the section and not to its skin.
* half the sum of the two voxel diagonals. Each position is a voxel center, and the true place can
  be half a diagonal away from it.

This is a choice of the comparison and not a physical limit. :attr:`HotSpotCheck.sensitivity`
gives the numbers of pairs for half and for twice the tolerance too, and every distance is in the
result. Each hot spot and each region is in one pair at most: as many pairs as possible, and
among those the smallest sum of distances.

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
disagreement, but nothing shows that they caused it, and there may be none.

Connectivity
------------

ADR 0014 leaves open whether the liquid is connected over faces (6) or corners too (26). Give the
regions with both, and the comparison is made with each; :attr:`HotSpotCheck.connectivity_matters`
says whether it differs.
"""

from __future__ import annotations

import itertools
import math
from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Any, Final

import numpy as np
from numpy.typing import NDArray

from mrfoundry.analysis.edt_field import distance_field_m
from mrfoundry.analysis.hot_spots import HotSpot, HotSpotAnalysis
from mrfoundry.core.validity import RuleWarning, WarningCode
from mrfoundry.mesh import MaterialCategory, MaterialDomain, VoxelGrid
from mrfoundry.solid import LiquidRegion, LiquidRegionsResult, SolidificationResult

type _Bools = NDArray[np.bool_]
type _Ints = NDArray[np.int64]
type _Floats = NDArray[np.float64]

HOT_SPOT_CHECK_NAME: Final = "mrfoundry.workflow.hot_spot_check"
HOT_SPOT_CHECK_VERSION: Final = "1"
"""Version of the comparison. Raise it when the same inputs give another result."""

RADIUS_SHARE: Final = 0.5
"""Tolerance as a share of the inscribed radius (module docstring, "The same place")."""

CELL_REACH_DIAGONALS: Final = 0.5
"""Largest distance from a voxel center to a point of its voxel, in voxel diagonals."""

TOLERANCE_SCALES: Final = (0.5, 1.0, 2.0)
"""Multiples of the tolerance for which the numbers of pairs are given."""

UNMATCHED_HOT_SPOTS_QUANTITY: Final = "hot_spots_without_last_to_freeze_region"
UNMATCHED_REGIONS_QUANTITY: Final = "last_to_freeze_regions_without_hot_spot"
ORDER_QUANTITY: Final = "hot_spot_order_conflicts"
CONNECTIVITY_QUANTITY: Final = "hot_spot_check_connectivity"
NOT_SOLID_QUANTITY: Final = "hot_spot_check_regions_not_solid"


class Circumstance(StrEnum):
    """Something at a place without a partner that can explain it (module docstring)."""

    CHILL = "chill"
    """The feeding zone touches a chill, which moves the last metal away from it."""
    THIN_SAND = "thin_sand"
    """Sand between the zone and metal opposite is thinner than the inscribed diameter of the
    zone, so both heat it. The comparison with the diameter is a scale, not a physical limit."""
    RISER = "riser"
    """The zone touches a riser, or the region holds riser cells."""
    GATING = "gating"
    """The zone touches gating, or the region holds gating cells."""
    RESOLUTION = "resolution"
    """The nearest candidate misses the tolerance by no more than the grids can tell apart."""
    FROZE_WITH_NEIGHBOR = "froze_with_neighbor"
    """No region froze last in the zone of the hot spot: its metal was solid before that of a
    neighboring zone, without being cut off."""
    PARTNER_TAKEN = "partner_taken"
    """A candidate within the tolerance is paired with another hot spot or region."""
    NOT_SOLID_AT_END = "not_solid_at_end"
    """The run ended while metal was not solid, so regions are missing."""


@dataclass(frozen=True)
class ZoneSurroundings:
    """What touches the metal of one feeding zone, on the grid of the run.

    Attributes:
        chill_area_m2: area of the cell faces between the zone and chills.
        riser_area_m2: the same for risers.
        gating_area_m2: the same for gating.
        sand_gap_m: thinnest sand between the zone and other metal straight across it along a
            grid axis; ``None`` if there is none.
    """

    chill_area_m2: float
    riser_area_m2: float
    gating_area_m2: float
    sand_gap_m: float | None


@dataclass(frozen=True)
class HotSpotPair:
    """A hot spot and the region that froze last at the same place.

    Attributes:
        zone: label of the hot spot.
        region: number of the region in its :class:`~mrfoundry.solid.LiquidRegionsResult`.
        distance_m: from the hot spot to the nearest last cell of the region.
        tolerance_m: the largest distance of a pair with this hot spot.
        inscribed_radius_m: size of the hot spot.
        seen_s: the last time the region was seen not solid.
        solid_by_s: the time by which it was solid.
    """

    zone: int
    region: int
    distance_m: float
    tolerance_m: float
    inscribed_radius_m: float
    seen_s: float
    solid_by_s: float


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
        region: its number.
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

    @property
    def agrees(self) -> bool:
        """Whether every hot spot and every region has a partner, no two pairs are in the wrong
        order and all metal froze."""
        return not (
            self.unmatched_hot_spots
            or self.unmatched_regions
            or self.order_conflicts
            or self.regions_not_solid
        )


@dataclass(frozen=True)
class HotSpotCheckResult:
    """Result of :func:`check_hot_spots`.

    Attributes:
        checks: one comparison for each connectivity given, in that order.
        connectivity_matters: whether they differ; ``None`` when only one was given.
        warnings: what disagrees (rule 11). The warnings of the two results are not repeated.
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


@dataclass(frozen=True, eq=False)
class _Case:
    """The two results on common terms."""

    analysis: HotSpotAnalysis
    domain: MaterialDomain
    positions_m: _Floats
    tolerance_m: _Floats
    grid_limit_m: float
    zones: NDArray[np.int32]
    """Feeding zone of every cell of the run, 0 where the hot-spot grid has no metal."""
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
            connectivity twice or is not of ``run``.
    """
    if not isinstance(analysis, HotSpotAnalysis):
        raise TypeError(f"analysis must be a HotSpotAnalysis, not {type(analysis).__name__}")
    if not isinstance(run, SolidificationResult):
        raise TypeError(f"run must be a SolidificationResult, not {type(run).__name__}")
    _check_regions(run, regions)
    _check_same_casting(analysis, run.domain)

    grid = analysis.field.grid
    grid_limit_m = CELL_REACH_DIAGONALS * (
        _diagonal_m(grid.spacing_m) + _diagonal_m(run.domain.spacing_m)
    )
    radii = np.array([spot.inscribed_radius_m for spot in analysis.hot_spots])
    # A distance equal to the tolerance is within it, whatever the rounding of the radius.
    rounding = np.array([analysis.field.rounding_rtol(radius) for radius in radii.tolist()])
    zones = _zones_on(run.domain, analysis)
    case = _Case(
        analysis=analysis,
        domain=run.domain,
        positions_m=np.array([spot.position_m for spot in analysis.hot_spots]),
        tolerance_m=(1.0 + rounding) * np.maximum(RADIUS_SHARE * radii, grid_limit_m),
        grid_limit_m=grid_limit_m,
        zones=zones,
        surroundings=_surroundings(run.domain, zones, len(analysis.hot_spots)),
    )
    checks = tuple(_compare(case, given) for given in regions)
    outcomes = {_outcome(check, given) for check, given in zip(checks, regions, strict=True)}
    matters = None if len(checks) == 1 else len(outcomes) > 1
    return HotSpotCheckResult(
        checks=checks,
        connectivity_matters=matters,
        warnings=_warnings(checks, matters),
        provenance={
            "name": HOT_SPOT_CHECK_NAME,
            "version": HOT_SPOT_CHECK_VERSION,
            "radius_share": RADIUS_SHARE,
            "cell_reach_diagonals": CELL_REACH_DIAGONALS,
            "tolerance_scales": list(TOLERANCE_SCALES),
            "connectivity": [given.connectivity for given in regions],
            "every_steps": [given.every_steps for given in regions],
            "hot_spot_grid_mask_sha256": grid.mask_sha256,
            "run_material_ids_sha256": run.domain.material_ids_sha256,
        },
    )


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
    solid_s = run.solidification_time_s.reshape(-1)
    for given in regions:
        same = given.end_time_s == run.end_time_s
        for region in _solid_regions(given):
            last = region.last_to_freeze
            assert last is not None
            if not same or int(last.cells[-1]) >= solid_s.size:
                same = False
                break
            times = solid_s[last.cells]
            slack_s = run.time_step.time_step_s  # the times of the cells are rounded
            same = bool(
                np.all((times >= last.seen_s - slack_s) & (times <= last.solid_by_s + slack_s))
            )
        if not same:
            raise ValueError(
                f"the liquid regions with connectivity {given.connectivity} are not those of the "
                "run: their times do not fit"
            )


def _solid_regions(given: LiquidRegionsResult) -> list[LiquidRegion]:
    return [region for region in given.regions if region.last_to_freeze is not None]


def _check_same_casting(analysis: HotSpotAnalysis, domain: MaterialDomain) -> None:
    grid = analysis.field.grid
    metal = domain.mask_of(*(c for c in MaterialCategory if c.is_metal))
    casting = domain.mask_of(MaterialCategory.CASTING)
    if not casting.any():
        raise ValueError("the run has no cells of a casting")
    limit_m = _diagonal_m(grid.spacing_m) + _diagonal_m(domain.spacing_m)
    only_here = grid.mask & ~_values_at(grid, domain, metal)
    only_there = casting & ~_values_at(domain, grid, grid.mask)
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
            raise ValueError(
                "the hot spots and the run are not of the same casting in the same coordinates in "
                f"meters: metal that is in {where} holds a sphere with a radius of {thick_m:.3g} "
                f"m, and the two grids explain no more than {limit_m:.3g} m"
            )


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


def _zones_on(domain: MaterialDomain, analysis: HotSpotAnalysis) -> NDArray[np.int32]:
    """The feeding zone of every metal cell of the run."""
    zones = _values_at(domain, analysis.field.grid, analysis.zones)
    zones[~domain.mask_of(*(c for c in MaterialCategory if c.is_metal))] = 0
    return zones


def _surroundings(
    domain: MaterialDomain, zones: NDArray[np.int32], count: int
) -> tuple[ZoneSurroundings, ...]:
    """What touches each zone, by the faces of the cells of the run."""
    touching = {
        category: domain.mask_of(category)
        for category in (MaterialCategory.CHILL, MaterialCategory.RISER, MaterialCategory.GATING)
    }
    area_m2 = {category: np.zeros(count + 1) for category in touching}
    sand = domain.mask_of(MaterialCategory.SAND)
    metal = domain.mask_of(*(c for c in MaterialCategory if c.is_metal))
    gap_m = np.full(count + 1, math.inf)
    for axis in range(3):
        face_m2 = math.prod(domain.spacing_m) / domain.spacing_m[axis]
        for flip in (False, True):
            way = slice(None, None, -1 if flip else 1)
            zone = np.moveaxis(zones, axis, 0)[way]
            for category, cells in touching.items():
                other = np.moveaxis(cells, axis, 0)[way]
                # A riser cell can lie in a zone, when the hot-spot grid holds the riser.
                faces = other[1:] & ~other[:-1] & (zone[:-1] > 0)
                area_m2[category] += face_m2 * np.bincount(zone[:-1][faces], minlength=count + 1)
            _sand_gaps(
                zone,
                np.moveaxis(sand, axis, 0)[way],
                np.moveaxis(metal, axis, 0)[way],
                domain.spacing_m[axis],
                gap_m,
            )
    return tuple(
        ZoneSurroundings(
            chill_area_m2=float(area_m2[MaterialCategory.CHILL][label]),
            riser_area_m2=float(area_m2[MaterialCategory.RISER][label]),
            gating_area_m2=float(area_m2[MaterialCategory.GATING][label]),
            sand_gap_m=float(gap_m[label]) if math.isfinite(gap_m[label]) else None,
        )
        for label in range(1, count + 1)
    )


def _sand_gaps(
    zone: NDArray[np.int32], sand: _Bools, metal: _Bools, step_m: float, gap_m: _Floats
) -> None:
    """Lower ``gap_m`` of each zone to the thinnest sand that metal follows along axis 0."""
    left = zone[0].copy()  # zone of the last metal passed on each line, 0 when sand cannot count
    thick = np.zeros(left.shape, dtype=np.int64)
    for layer in range(1, zone.shape[0]):
        closed = metal[layer] & (thick > 0) & (left > 0)
        np.minimum.at(gap_m, left[closed], thick[closed] * step_m)
        thick = np.where(sand[layer], thick + 1, 0)
        left = np.where(metal[layer], zone[layer], np.where(sand[layer], left, 0))


def _distances_m(case: _Case, solid: list[LiquidRegion]) -> _Floats:
    """From each hot spot (row) to the nearest last cell of each region (column)."""
    if not solid:
        return np.empty((len(case.positions_m), 0))
    cells = [region.last_to_freeze.cells for region in solid if region.last_to_freeze is not None]
    index = np.stack(np.unravel_index(np.concatenate(cells), case.domain.shape), axis=1)
    centers_m = np.asarray(case.domain.origin_m) + (index + 0.5) * np.asarray(case.domain.spacing_m)
    first = np.cumsum([0, *(c.size for c in cells[:-1])])
    return np.array(
        [
            np.minimum.reduceat(np.linalg.norm(centers_m - at, axis=1), first)
            for at in case.positions_m
        ]
    )


def _match(distance_m: _Floats, tolerance_m: _Floats) -> list[tuple[int, int]]:
    """Pairs within the tolerance: as many as possible, then the smallest sum of distances."""
    allowed = distance_m <= tolerance_m[:, None]
    if not allowed.any():
        return []
    from scipy.optimize import linear_sum_assignment  # heavy: keep it off the import path

    # One more pair always lowers the cost, because a pair that is not allowed costs more than
    # all allowed distances together. The added 1 m only keeps that true when these are all 0.
    refused = math.fsum(distance_m[allowed].tolist()) + 1.0
    rows, columns = linear_sum_assignment(np.where(allowed, distance_m, refused))
    return [(int(i), int(j)) for i, j in zip(rows, columns, strict=True) if allowed[i, j]]


def _compare(case: _Case, given: LiquidRegionsResult) -> HotSpotCheck:
    solid = _solid_regions(given)
    open_count = sum(region.end is None for region in given.regions)
    distance_m = _distances_m(case, solid)
    spots = case.analysis.hot_spots
    found = _match(distance_m, case.tolerance_m)
    pairs = tuple(
        _pair(spots[i], solid[j], float(distance_m[i, j]), float(case.tolerance_m[i]))
        for i, j in found
    )
    spots_left = sorted(set(range(len(spots))) - {i for i, _ in found})
    regions_left = sorted(set(range(len(solid))) - {j for _, j in found})
    zone_of = [_zone_of(case, region) for region in solid]
    conflicts, agreements, undecided = _order(
        pairs, _diagonal_m(case.analysis.field.grid.spacing_m)
    )
    return HotSpotCheck(
        connectivity=given.connectivity,
        pairs=pairs,
        unmatched_hot_spots=tuple(
            _unmatched_hot_spot(case, i, solid, distance_m[i], zone_of, open_count > 0)
            for i in spots_left
        ),
        unmatched_regions=tuple(
            _unmatched_region(case, solid[j], distance_m[:, j], zone_of[j], open_count > 0)
            for j in regions_left
        ),
        order_conflicts=conflicts,
        order_agreements=agreements,
        order_undecided=undecided,
        sensitivity=tuple(
            Sensitivity(scale, count, len(spots) - count, len(solid) - count)
            for scale in TOLERANCE_SCALES
            for count in [len(_match(distance_m, scale * case.tolerance_m))]
        ),
        regions_not_solid=open_count,
    )


def _pair(
    spot: HotSpot, region: LiquidRegion, distance_m: float, tolerance_m: float
) -> HotSpotPair:
    last = region.last_to_freeze
    assert last is not None
    return HotSpotPair(
        zone=spot.zone,
        region=region.number,
        distance_m=distance_m,
        tolerance_m=tolerance_m,
        inscribed_radius_m=spot.inscribed_radius_m,
        seen_s=last.seen_s,
        solid_by_s=last.solid_by_s,
    )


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
        if large.inscribed_radius_m - small.inscribed_radius_m <= same_radius_m:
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
            (Circumstance.RISER, around.riser_area_m2 > 0.0),
            (Circumstance.GATING, around.gating_area_m2 > 0.0),
        )
        if holds
    ]


def _limited_by_grid(case: _Case, spot: int, distance_m: float) -> bool:
    """Whether the voxels decide that these two are no pair."""
    tolerance_m = float(case.tolerance_m[spot])
    return tolerance_m < distance_m <= tolerance_m + case.grid_limit_m


def _unmatched_hot_spot(
    case: _Case,
    index: int,
    solid: list[LiquidRegion],
    distance_m: _Floats,
    zone_of: list[int | None],
    metal_left: bool,
) -> UnmatchedHotSpot:
    spot = case.analysis.hot_spots[index]
    tolerance_m = float(case.tolerance_m[index])
    nearest = int(np.argmin(distance_m)) if solid else None
    nearest_m = math.inf if nearest is None else float(distance_m[nearest])
    circumstances = _around(case, spot.zone)
    if _limited_by_grid(case, index, nearest_m):
        circumstances.append(Circumstance.RESOLUTION)
    if metal_left:
        circumstances.append(Circumstance.NOT_SOLID_AT_END)
    elif spot.zone not in zone_of:
        circumstances.append(Circumstance.FROZE_WITH_NEIGHBOR)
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
    if _limited_by_grid(case, nearest, float(distance_m[nearest])):
        circumstances.append(Circumstance.RESOLUTION)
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


def _outcome(check: HotSpotCheck, given: LiquidRegionsResult) -> tuple[Any, ...]:
    """What the comparison found, without the numbers of the regions, which depend on the
    connectivity: their last cells name them."""
    cells = {
        region.number: region.last_to_freeze.cells.tobytes()
        for region in given.regions
        if region.last_to_freeze is not None
    }
    return (
        tuple((pair.zone, cells[pair.region]) for pair in check.pairs),
        frozenset(cells[left.region] for left in check.unmatched_regions),
        check.regions_not_solid,
    )


def _warnings(checks: tuple[HotSpotCheck, ...], matters: bool | None) -> tuple[RuleWarning, ...]:
    warnings: list[RuleWarning] = []

    def warn(quantity: str, value: float | None, message: str) -> None:
        warnings.append(
            RuleWarning(
                code=WarningCode.OUT_OF_RANGE, quantity=quantity, value=value, message=message
            )
        )

    for check in checks:
        of = f"(liquid regions with connectivity {check.connectivity})"
        if check.unmatched_hot_spots:
            labels = ", ".join(str(left.zone) for left in check.unmatched_hot_spots)
            warn(
                UNMATCHED_HOT_SPOTS_QUANTITY,
                float(len(check.unmatched_hot_spots)),
                f"no metal froze last at hot spot {labels} {of}: the geometry and the simulation "
                "disagree there",
            )
        if check.unmatched_regions:
            warn(
                UNMATCHED_REGIONS_QUANTITY,
                float(len(check.unmatched_regions)),
                f"{len(check.unmatched_regions)} region(s) froze last away from every hot spot "
                f"{of}: the geometry and the simulation disagree there",
            )
        if check.order_conflicts:
            text = ", ".join(f"{large} before {small}" for large, small in check.order_conflicts)
            warn(
                ORDER_QUANTITY,
                float(len(check.order_conflicts)),
                f"the larger hot spot froze earlier than the smaller one {of}: {text}",
            )
        if check.regions_not_solid:
            warn(
                NOT_SOLID_QUANTITY,
                float(check.regions_not_solid),
                f"{check.regions_not_solid} region(s) were not solid when the run ended {of}: "
                "where they freeze last is not known",
            )
    if matters:
        warn(
            CONNECTIVITY_QUANTITY,
            None,
            "the comparison depends on whether liquid cells that touch only at an edge or a corner "
            "are connected",
        )
    return tuple(warnings)
