"""Hot spots and feeding zones of a casting from its distance field (ADR 0011, proposed).

A **hot spot** is a local maximum of the distance field (EDT, :mod:`.edt_field`): a place
that is farther from the casting surface than everything around it, so the last to
solidify in the geometric approximation. A **feeding zone** is the part of the casting
that drains toward one hot spot along the paths of steepest ascent of the field
(``lit_modulus.md`` in ``mrfoundry-internal``: hot spots as local maxima of the EDT or
modulus field, feeding zones by partitioning the field from the maxima, feeding paths as
paths of steepest ascent). The partition itself is our own method: ADR 0005 records that the
review found no literature for it, so it needs validation on the T0 and T3 castings.

Method
------

1. **Steepest ascent.** Every voxel inside the solid points to the neighbor (26-connected)
   with the steepest ascent ``(d_neighbor - d_voxel) / distance``, among the neighbors with
   a strictly larger distance. A voxel with no such neighbor lies on a plateau of equal
   values. A plateau that has a voxel next to an equal-valued voxel outside the plateau
   drains through that voxel (a shelf); a plateau without one is a **regional maximum**.
   Following the pointers from every voxel (pointer doubling) ends at a regional maximum:
   the voxels that end at the same maximum form its **basin**.
2. **Prominence.** On a voxel grid, the distance field has spurious maxima: along the axis
   of a cylinder or the mid-plane of a plate the values wobble with the position of the
   voxel centers. The **prominence** of a maximum is how far the field must descend from
   it before a higher maximum can be reached: ``d_peak - d_saddle``, where ``d_saddle`` is
   the highest pass (the largest ``min(d_u, d_v)`` over neighboring voxels ``u``, ``v`` of
   two basins) on the way to a higher maximum. It is computed by merging basins in the
   order of decreasing pass height, the lower maximum dying into the higher one (0-dimensional
   persistence). The highest maximum of each connected body never dies: its prominence is
   ``None``.
3. **Hot spots.** A maximum is a hot spot when its prominence is larger than
   ``min_prominence_m``, or it is the highest maximum of its body. The default threshold is
   :data:`DEFAULT_MIN_PROMINENCE_DIAGONALS` voxel diagonals (see "Threshold").
4. **Feeding zones.** The basins are flooded from the hot spots in the order of decreasing
   pass height: a basin without a hot spot joins the zone it meets over its highest pass,
   and two zones that both hold a hot spot never merge (watershed from markers on the basin
   adjacency graph). Every voxel inside the solid belongs to exactly one zone, and every
   zone is connected.
5. **Necks.** Two zones that touch are connected by a neck. Its radius is the highest pass
   between them, the radius of the largest sphere that can move from one zone to the
   other. A riser on one zone feeds the other only through this neck (the Heuvers
   criterion, ``lit_modulus.md``).

Threshold
---------

A voxel is inside when its center is inside the solid, so the segment from an inside voxel
center to an outside one crosses the surface: the distance field never underestimates the
true distance to the surface. It overestimates it by up to about half a voxel diagonal, the
distance from the surface to the nearest outside voxel center. A maximum that does not
exist in the solid (true prominence 0) can therefore show a prominence up to about half a
diagonal on the grid. The default threshold is one voxel diagonal
(:data:`DEFAULT_MIN_PROMINENCE_DIAGONALS` = 1), twice that bound. Measured on 120 solids
with random orientation and position against the grid (40 each of cylinders, spheres and
plates with radii or half thicknesses of 2 to 20 voxels, cubic voxels; the slow test in
``tests/test_hot_spots.py``): the largest spurious prominence was 0.78 voxel edges, against
a threshold of ``sqrt(3) = 1.73`` voxel edges. It is a numerical
tolerance derived from the grid, not a physical constant; a caller can pass another
``min_prominence_m``, and it is recorded in the provenance. A real hot spot whose
prominence is below the threshold is not resolved by the grid: a finer grid (the
convergence study h vs h/2) shows it.

Core and position
-----------------

The field around a hot spot can be flat (the mid-plane of a plate, the axis of a
cylinder), so its single highest voxel says little. The **core** of a hot spot is the
connected set of voxels of its zone, containing the peak, whose distance is within
``min_prominence_m`` of the peak: the voxels that cannot be told from the peak on this
grid. The reported position is the core voxel nearest to the core centroid; the peak voxel
and the core centroid are reported too.

Warnings (rule 11)
------------------

A hot spot whose inscribed diameter ``2 d_peak`` is less than
:data:`mrfoundry.mesh.resolution.MIN_VOXELS_ACROSS_WALL` voxels of the largest edge (beyond
the rounding error of the field) is not resolved by the grid: its position and its
existence depend on the grid.

Feeding-zone moduli
-------------------

:func:`zone_moduli` gives the modulus ``V/A`` of every zone with
:func:`mrfoundry.analysis.modulus.region_modulus` (ADR 0005, option 1): the cooling area of
a zone is the casting surface attributed to it, without the necks to neighboring zones.

All quantities are SI. Nothing here is a physical constant.
"""

from __future__ import annotations

import itertools
import math
from dataclasses import dataclass
from typing import Any, Final

import numpy as np
from numpy.typing import ArrayLike, NDArray
from scipy import ndimage

from mrfoundry.analysis.edt_field import DistanceField
from mrfoundry.analysis.modulus import RegionModulus, attribute_surface, region_modulus
from mrfoundry.core.validity import RuleWarning, WarningCode
from mrfoundry.mesh.resolution import MIN_VOXELS_ACROSS_WALL, voxels_across_wall_range

__all__ = [
    "DEFAULT_MIN_PROMINENCE_DIAGONALS",
    "HOT_SPOT_METHOD",
    "HOT_SPOT_METHOD_VERSION",
    "HOT_SPOT_VOXELS_ACROSS_QUANTITY",
    "HotSpot",
    "HotSpotAnalysis",
    "ZoneConnection",
    "find_hot_spots",
    "zone_moduli",
]

HOT_SPOT_METHOD: Final = "mrfoundry.analysis.hot_spots.steepest_ascent_persistence"
"""Name of the hot spot and feeding zone method recorded in the provenance."""

HOT_SPOT_METHOD_VERSION: Final = "1"
"""Version of the method. Bump it whenever the same field would give different hot spots
or zones."""

DEFAULT_MIN_PROMINENCE_DIAGONALS: Final = 1.0
"""Default prominence threshold of a hot spot, in voxel diagonals ``|spacing|``. A numerical
tolerance derived from the accuracy of the distance field (twice its half-diagonal bound),
not a physical constant (module docstring, "Threshold")."""

HOT_SPOT_VOXELS_ACROSS_QUANTITY: Final = "hot_spot_voxels_across"
"""Quantity name of the warning about a hot spot that the grid does not resolve."""

_STRUCTURE_26: Final = np.ones((3, 3, 3), dtype=bool)
_OFFSETS: Final[tuple[tuple[int, int, int], ...]] = tuple(
    (i, j, k) for i, j, k in itertools.product((-1, 0, 1), repeat=3) if (i, j, k) != (0, 0, 0)
)
"""The 26 neighbor offsets in a fixed order; ties are broken by this order."""
_HALF_OFFSETS: Final[tuple[tuple[int, int, int], ...]] = tuple(o for o in _OFFSETS if o > (0, 0, 0))
"""13 offsets, one of each pair ``o`` and ``-o``, to visit every neighbor pair once."""


@dataclass(frozen=True)
class HotSpot:
    """One hot spot and the feeding zone that drains toward it.

    Attributes:
        zone: Label of the feeding zone in :attr:`HotSpotAnalysis.zones` (1, 2, ... in the
            order of decreasing ``inscribed_radius_m``).
        index: Voxel index of the reported position: the core voxel nearest to the core
            centroid.
        position_m: Center of that voxel, in meters.
        inscribed_radius_m: Distance field at the peak: the radius of the largest sphere
            inscribed at the hot spot.
        peak_index: Voxel index of the highest voxel of the zone.
        prominence_m: ``d_peak - d_saddle`` toward a higher hot spot; ``None`` for the
            highest hot spot of a connected body.
        core_voxel_count: Number of voxels in the core (module docstring).
        core_centroid_m: Centroid of the core voxel centers, in meters (it can lie outside
            the core when the core is curved).
        zone_voxel_count: Number of voxels in the feeding zone.
        zone_volume_m3: Voxel volume of the feeding zone.
        warnings: Warnings (rule 11).
    """

    zone: int
    index: tuple[int, int, int]
    position_m: tuple[float, float, float]
    inscribed_radius_m: float
    peak_index: tuple[int, int, int]
    prominence_m: float | None
    core_voxel_count: int
    core_centroid_m: tuple[float, float, float]
    zone_voxel_count: int
    zone_volume_m3: float
    warnings: tuple[RuleWarning, ...] = ()

    def to_provenance(self) -> dict[str, Any]:
        """JSON-serializable record of the hot spot."""
        return {
            "zone": self.zone,
            "index": list(self.index),
            "position_m": list(self.position_m),
            "inscribed_radius_m": self.inscribed_radius_m,
            "peak_index": list(self.peak_index),
            "prominence_m": self.prominence_m,
            "core_voxel_count": self.core_voxel_count,
            "core_centroid_m": list(self.core_centroid_m),
            "zone_voxel_count": self.zone_voxel_count,
            "zone_volume_m3": self.zone_volume_m3,
        }


@dataclass(frozen=True)
class ZoneConnection:
    """A neck between two feeding zones that touch.

    Attributes:
        zone_a: The zone with the smaller label.
        zone_b: The zone with the larger label.
        neck_radius_m: Highest pass between the zones: the largest ``min(d_u, d_v)`` over
            neighboring voxels ``u`` in one zone and ``v`` in the other.
    """

    zone_a: int
    zone_b: int
    neck_radius_m: float

    def to_provenance(self) -> dict[str, Any]:
        """JSON-serializable record of the neck."""
        return {"zones": [self.zone_a, self.zone_b], "neck_radius_m": self.neck_radius_m}


@dataclass(frozen=True, eq=False)
class HotSpotAnalysis:
    """Hot spots, feeding zones and necks of one distance field (:func:`find_hot_spots`).

    Attributes:
        field: The distance field the analysis was made on.
        zones: Read-only int32 array of the grid shape: 0 outside the solid, otherwise the
            label of the feeding zone of the voxel (:attr:`HotSpot.zone`).
        hot_spots: One hot spot per zone, in the order of the zone labels.
        connections: Necks between touching zones, sorted by ``(zone_a, zone_b)``.
        min_prominence_m: Prominence threshold the hot spots were selected with.
        regional_maxima: Number of regional maxima of the field before the selection.
        warnings: All warnings of the hot spots (rule 11).
    """

    field: DistanceField
    zones: NDArray[np.int32]
    hot_spots: tuple[HotSpot, ...]
    connections: tuple[ZoneConnection, ...]
    min_prominence_m: float
    regional_maxima: int
    warnings: tuple[RuleWarning, ...] = ()

    @property
    def has_warnings(self) -> bool:
        """Whether the analysis carries at least one warning."""
        return bool(self.warnings)

    def to_provenance(self) -> dict[str, Any]:
        """JSON-serializable record of the method, the parameters and the results."""
        return {
            "method": HOT_SPOT_METHOD,
            "version": HOT_SPOT_METHOD_VERSION,
            "min_prominence_m": self.min_prominence_m,
            "regional_maxima": self.regional_maxima,
            "hot_spots": [spot.to_provenance() for spot in self.hot_spots],
            "connections": [connection.to_provenance() for connection in self.connections],
        }


class _UnionFind:
    """Union-find over ``0..n-1`` with path halving."""

    def __init__(self, n: int) -> None:
        self.parent = list(range(n))

    def find(self, i: int) -> int:
        parent = self.parent
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i


def _pair_maxima(
    a: NDArray[np.int64], b: NDArray[np.int64], value: NDArray[np.float64], n: int
) -> tuple[NDArray[np.int64], NDArray[np.int64], NDArray[np.float64]]:
    """Largest ``value`` for each unordered pair ``(a, b)`` with ``a != b``, labels below ``n``."""
    low = np.minimum(a, b)
    high = np.maximum(a, b)
    key = low * n + high
    if key.size == 0:
        empty = np.empty(0, dtype=np.int64)
        return empty, empty, np.empty(0, dtype=np.float64)
    order = np.argsort(key, kind="stable")
    key = key[order]
    value = value[order]
    starts = np.flatnonzero(np.r_[True, key[1:] != key[:-1]])
    best = np.maximum.reduceat(value, starts)
    unique = key[starts]
    return unique // n, unique % n, best


def find_hot_spots(
    field: DistanceField, *, min_prominence_m: float | None = None
) -> HotSpotAnalysis:
    """Find the hot spots, feeding zones and necks of a distance field (module docstring).

    Args:
        field: Distance field of the casting from :func:`.edt_field.distance_field_m`.
        min_prominence_m: Prominence a maximum needs to be a hot spot, in meters; by
            default :data:`DEFAULT_MIN_PROMINENCE_DIAGONALS` voxel diagonals.

    Returns:
        The hot spots with their zones, the zone label array and the necks.

    Raises:
        TypeError: If ``field`` is not a :class:`~.edt_field.DistanceField`.
        ValueError: If ``min_prominence_m`` is negative or not finite, or the grid has no
            voxel inside the solid.
    """
    if not isinstance(field, DistanceField):
        raise TypeError(f"find_hot_spots takes a DistanceField, got {type(field).__name__}")
    grid = field.grid
    if min_prominence_m is None:
        diagonal = math.sqrt(sum(step * step for step in grid.spacing_m))
        min_prominence_m = DEFAULT_MIN_PROMINENCE_DIAGONALS * diagonal
    if not (math.isfinite(min_prominence_m) and min_prominence_m >= 0.0):
        raise ValueError(f"min_prominence_m must be finite and >= 0, got {min_prominence_m}")
    if grid.inside_count == 0:
        raise ValueError("the grid has no voxel inside the solid")

    # Compact indexing: inside voxels in C order of the grid, with a padded lookup table so
    # that neighbors of border voxels are outside.
    mask = np.pad(np.asarray(grid.mask, dtype=bool), 1)
    padded_shape = mask.shape
    strides = (padded_shape[1] * padded_shape[2], padded_shape[2], 1)
    inside = np.flatnonzero(mask)
    n = inside.size
    # int32 keeps the table at 4 bytes per cell (MAX_CELLS cells fit easily).
    lookup = np.full(mask.size, -1, dtype=np.int32)
    lookup[inside] = np.arange(n, dtype=np.int32)
    values = np.asarray(field.values_m[grid.mask], dtype=np.float64)
    spacing = np.asarray(grid.spacing_m, dtype=np.float64)

    def neighbors(offset: tuple[int, int, int]) -> NDArray[np.int64]:
        delta = offset[0] * strides[0] + offset[1] * strides[1] + offset[2] * strides[2]
        found: NDArray[np.int64] = lookup[inside + delta].astype(np.int64)
        return found

    # 1. Steepest ascent pointers and plateaus.
    best = np.full(n, -1, dtype=np.int64)
    best_slope = np.zeros(n, dtype=np.float64)
    for offset in _OFFSETS:
        other = neighbors(offset)
        valid = other >= 0
        neighbor_values = np.where(valid, values[np.maximum(other, 0)], -np.inf)
        slope = (neighbor_values - values) / float(np.linalg.norm(np.asarray(offset) * spacing))
        better = valid & (neighbor_values > values) & (slope > best_slope)
        best[better] = other[better]
        best_slope[better] = slope[better]
    flat = best < 0

    flat_padded = np.zeros(mask.size, dtype=bool)
    flat_padded[inside[flat]] = True
    plateau_padded, plateau_count = ndimage.label(
        flat_padded.reshape(padded_shape), structure=_STRUCTURE_26
    )
    plateau = np.asarray(plateau_padded, dtype=np.int64).ravel()[inside]  # 0 = not flat
    del plateau_padded, flat_padded

    # A plateau drains through an equal-valued voxel that has a higher neighbor.
    exit_of = np.full(plateau_count + 1, n, dtype=np.int64)
    flat_ids = np.flatnonzero(flat)
    for offset in _OFFSETS:
        other = neighbors(offset)[flat_ids]
        valid = other >= 0
        safe = np.maximum(other, 0)
        is_exit = valid & ~flat[safe] & (values[safe] == values[flat_ids])
        np.minimum.at(exit_of, plateau[flat_ids[is_exit]], other[is_exit])
    representative = np.full(plateau_count + 1, n, dtype=np.int64)
    np.minimum.at(representative, plateau[flat_ids], flat_ids)
    drains = exit_of < n
    pointer = best.copy()
    target = np.where(drains, exit_of, representative)
    pointer[flat_ids] = target[plateau[flat_ids]]

    while True:
        following = pointer[pointer]
        if np.array_equal(following, pointer):
            break
        pointer = following
    roots, basin = np.unique(pointer, return_inverse=True)
    basin = basin.astype(np.int64)
    basin_count = roots.size
    peaks = values[roots]

    # Highest pass between every pair of touching basins.
    pair_a: list[NDArray[np.int64]] = []
    pair_b: list[NDArray[np.int64]] = []
    pair_v: list[NDArray[np.float64]] = []
    for offset in _HALF_OFFSETS:
        other = neighbors(offset)
        valid = other >= 0
        here = np.flatnonzero(valid)
        there = other[valid]
        cross = basin[here] != basin[there]
        here = here[cross]
        there = there[cross]
        a, b, v = _pair_maxima(
            basin[here], basin[there], np.minimum(values[here], values[there]), basin_count
        )
        pair_a.append(a)
        pair_b.append(b)
        pair_v.append(v)
    edge_a, edge_b, edge_v = _pair_maxima(
        np.concatenate(pair_a), np.concatenate(pair_b), np.concatenate(pair_v), basin_count
    )
    edge_order = np.lexsort((edge_b, edge_a, -edge_v))

    # Rank of the peaks: higher value first, ties by voxel order.
    peak_rank = np.empty(basin_count, dtype=np.int64)
    peak_rank[np.lexsort((roots, -peaks))] = np.arange(basin_count)

    # 2. Prominence by merging basins in the order of decreasing pass (elder rule).
    union = _UnionFind(basin_count)
    top = list(range(basin_count))
    prominence: list[float | None] = [None] * basin_count
    for e in edge_order.tolist():
        ra = union.find(int(edge_a[e]))
        rb = union.find(int(edge_b[e]))
        if ra == rb:
            continue
        ta, tb = top[ra], top[rb]
        elder, younger = (ta, tb) if peak_rank[ta] < peak_rank[tb] else (tb, ta)
        prominence[younger] = float(peaks[younger] - edge_v[e])
        union.parent[rb] = ra
        top[ra] = elder

    hot = [p is None or p > min_prominence_m for p in prominence]

    # 4. Feeding zones: flood the basins from the hot spots (watershed from markers).
    union = _UnionFind(basin_count)
    marker = [b if hot[b] else -1 for b in range(basin_count)]
    for e in edge_order.tolist():
        ra = union.find(int(edge_a[e]))
        rb = union.find(int(edge_b[e]))
        if ra == rb or (marker[ra] >= 0 and marker[rb] >= 0):
            continue
        union.parent[rb] = ra
        if marker[ra] < 0:
            marker[ra] = marker[rb]
    zone_marker = np.array([marker[union.find(b)] for b in range(basin_count)], dtype=np.int64)

    hot_basins = np.array([b for b in range(basin_count) if hot[b]], dtype=np.int64)
    hot_basins = hot_basins[np.argsort(peak_rank[hot_basins], kind="stable")]
    zone_of_basin_marker = np.full(basin_count, -1, dtype=np.int64)
    zone_of_basin_marker[hot_basins] = np.arange(hot_basins.size)
    basin_zone = zone_of_basin_marker[zone_marker]
    zone = basin_zone[basin]  # 0-based zone per inside voxel
    zone_count = hot_basins.size

    # 5. Necks between zones.
    a_zone = basin_zone[edge_a]
    b_zone = basin_zone[edge_b]
    between = a_zone != b_zone
    neck_a, neck_b, neck_v = _pair_maxima(
        a_zone[between], b_zone[between], edge_v[between], zone_count
    )

    # Cores: voxels of the zone, connected to the peak, within the threshold of the peak.
    zone_peak = peaks[hot_basins]
    core = values >= zone_peak[zone] - min_prominence_m
    core_padded = np.zeros(mask.size, dtype=bool)
    core_padded[inside[core]] = True
    component_padded, _ = ndimage.label(core_padded.reshape(padded_shape), structure=_STRUCTURE_26)
    component = np.asarray(component_padded, dtype=np.int64).ravel()[inside]
    del component_padded, core_padded
    peak_voxel = roots[hot_basins]
    in_core = core & (component == component[peak_voxel][zone])

    unpadded = np.stack(np.unravel_index(inside, padded_shape), axis=1) - 1
    origin = np.asarray(grid.origin_m, dtype=np.float64)
    centers = origin + (unpadded + 0.5) * spacing
    core_ids = np.flatnonzero(in_core)
    core_zone = zone[core_ids]
    core_count = np.bincount(core_zone, minlength=zone_count)
    centroid = (
        np.stack(
            [
                np.bincount(core_zone, weights=centers[core_ids, axis], minlength=zone_count)
                for axis in range(3)
            ],
            axis=1,
        )
        / core_count[:, None]
    )
    distance = np.linalg.norm(centers[core_ids] - centroid[core_zone], axis=1)
    order = np.lexsort((core_ids, distance, core_zone))
    first = np.flatnonzero(np.r_[True, core_zone[order][1:] != core_zone[order][:-1]])
    position_voxel = core_ids[order[first]]

    zone_count_voxels = np.bincount(zone, minlength=zone_count)
    voxel_volume = grid.voxel_volume_m3
    largest_edge = grid.max_spacing_m
    hot_spots: list[HotSpot] = []
    all_warnings: list[RuleWarning] = []
    for z in range(zone_count):
        hot_basin = int(hot_basins[z])
        radius = float(zone_peak[z])
        warnings: tuple[RuleWarning, ...] = ()
        across = 2.0 * radius / largest_edge
        # A diameter of exactly MIN_VOXELS_ACROSS_WALL voxels is resolved, also when the
        # single-precision field puts it a rounding error below.
        if across * (1.0 + field.rounding_rtol(radius)) < MIN_VOXELS_ACROSS_WALL:
            warnings = (
                RuleWarning(
                    code=WarningCode.OUT_OF_RANGE,
                    quantity=HOT_SPOT_VOXELS_ACROSS_QUANTITY,
                    value=across,
                    valid_range=voxels_across_wall_range(MIN_VOXELS_ACROSS_WALL),
                    message=(
                        f"hot spot {z + 1} has an inscribed diameter of only {across:.2f} "
                        f"voxels (fewer than {MIN_VOXELS_ACROSS_WALL:g}); its position and "
                        "its existence depend on the grid"
                    ),
                ),
            )
            all_warnings.extend(warnings)
        p = int(position_voxel[z])
        k = int(peak_voxel[z])
        hot_spots.append(
            HotSpot(
                zone=z + 1,
                index=(int(unpadded[p, 0]), int(unpadded[p, 1]), int(unpadded[p, 2])),
                position_m=(float(centers[p, 0]), float(centers[p, 1]), float(centers[p, 2])),
                inscribed_radius_m=radius,
                peak_index=(int(unpadded[k, 0]), int(unpadded[k, 1]), int(unpadded[k, 2])),
                prominence_m=prominence[hot_basin],
                core_voxel_count=int(core_count[z]),
                core_centroid_m=(
                    float(centroid[z, 0]),
                    float(centroid[z, 1]),
                    float(centroid[z, 2]),
                ),
                zone_voxel_count=int(zone_count_voxels[z]),
                zone_volume_m3=float(zone_count_voxels[z]) * voxel_volume,
                warnings=warnings,
            )
        )

    zones = np.zeros(grid.shape, dtype=np.int32)
    zones[grid.mask] = (zone + 1).astype(np.int32)
    zones.flags.writeable = False
    connections = tuple(
        ZoneConnection(zone_a=int(a) + 1, zone_b=int(b) + 1, neck_radius_m=float(v))
        for a, b, v in zip(neck_a.tolist(), neck_b.tolist(), neck_v.tolist(), strict=True)
    )
    return HotSpotAnalysis(
        field=field,
        zones=zones,
        hot_spots=tuple(hot_spots),
        connections=connections,
        min_prominence_m=float(min_prominence_m),
        regional_maxima=basin_count,
        warnings=tuple(all_warnings),
    )


def zone_moduli(analysis: HotSpotAnalysis, triangles_m: ArrayLike) -> tuple[RegionModulus, ...]:
    """Modulus ``V/A`` of every feeding zone (ADR 0005, option 1).

    The casting surface is attributed to the zones once and shared between them; the necks
    between zones are not cooling surface.

    Args:
        analysis: Result of :func:`find_hot_spots`.
        triangles_m: Triangles of the closed surface mesh of the casting, shape
            ``(n, 3, 3)``, in meters.

    Returns:
        One modulus per zone, in the order of the zone labels.
    """
    grid = analysis.field.grid
    attribution = attribute_surface(grid, analysis.zones, triangles_m)
    return tuple(
        region_modulus(grid, analysis.zones, spot.zone, triangles_m, attribution=attribution)
        for spot in analysis.hot_spots
    )
