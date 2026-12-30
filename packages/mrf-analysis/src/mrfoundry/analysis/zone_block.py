"""The thick part of a feeding zone, and the warning when its modulus is well above that of
the zone (issue #2527).

A feeding zone is everything that drains toward one hot spot, so it also holds the thin walls and
bars around the thick place, or the thin end of a taper. They cool fast and pull the modulus
``V/A`` of the whole zone down: a boss on a thin plate gets a modulus close to that of the plate,
and a riser sized from it can freeze before the boss. This module finds the **block**, the thick
part of the zone, and its modulus, and compares the two. It changes no zone and no zone modulus; it
only warns (:data:`ZONE_BLOCK_MODULUS_QUANTITY`). Which of the two moduli sizes a riser is an open
decision (issue #2209).

The block
---------

1. **Core.** With ``r`` the inscribed radius of the hot spot and ``k`` the largest neck radius of
   the zone (0 without a neck), the core is the part of the zone that holds the peak and lies
   farther from the surface than ``k + CORE_LEVEL (r - k)``, half way between the two.
2. **Spheres.** The block holds every voxel of the zone inside an inscribed sphere of the core.
   The spheres are taken at :data:`SPHERE_LEVELS` radii from the level of the core to ``r``.
3. **The rest.** The spheres leave out edges and corners. Every other voxel climbs the distance
   field by steepest ascent, the way the zones are made. It belongs to the block when it meets
   a sphere before it comes to a place where the field hardly rises any more (a slope below
   :data:`WALL_SLOPE`): there it has reached the middle of a wall or a bar. In the bisector of
   an edge with the angle ``a`` the field rises with the slope ``sin(a / 2)``, so an edge
   sharper than about 29 degrees counts as a thin wall.

The surface and the volume are split like those of the zones, with the rest of the solid as a
region of its own (:func:`attribute_zones_and_blocks`). A wall thinner than a voxel can have no
voxel, so the block cannot leave it out. Its surface is far from every voxel and does not count for
the block, but it does for the zone (issue #2528); its metal counts for both. On 7 made-up castings
with walls of 3 and 4 mm and voxels of 8 to 15 mm, the modulus of the block was 4.5 % below to 5.2 %
above that at 1.5 mm wherever both grids gave the same zones. It was three times as high for a
housing whose floor of 6 mm had no voxel at 15 mm; such a zone gets no modulus for a riser. The part
of such walls near the voxels does count for the block: with ribs of 1.5 to 3 mm all over four faces
of a 60 mm cube, its modulus at 10 mm was down to half of that at 1.5 to 2 mm.
:func:`with_riser_moduli` limits that error for a compact block only, not for a plate with ribs.

The numbers are our own choices for a numerical definition, not physical constants. Solids
without a thin part (a cube, a plate, a disk, bars, cylinders, a prism with angles of 60 degrees,
turned against the grid) got no warning: their block had the modulus of the zone, that of the
prism up to 4.1 % more. A block of 40 mm on a plate of 8 mm has 7.69 mm by hand, without the
strip where the plate joins it, and 7.64 to 7.69 mm here with 2 mm voxels in 6 poses. That is 1.73
to 1.75 times the modulus of the zone when the plate has 120 x 120 mm, and 1.34 to 1.36 times for
a plate of 16 mm.

Compared with our solidification solver on 16 made-up castings that warn, each with a poor and a
good conductor of heat (2 mm cells), the modulus of the block was 7 % below to 18 % above the
solver for the poor one and up to 35 % above it for the good one: the solver also counts the heat
that flows into the thin wall, the block does not. That of the zone was 3 to 34 % below the solver.
A block around crossing plates is worse ("Limits").

Limits
------

* A wall thicker than half of the thick place (its half thickness above the level of the core)
  is not split off, and a junction of walls or ribs of similar thickness has no thick part of its
  own in this sense. There is no warning then, although the modulus can be too low: by up to 32 %
  against our solver (a pad of 60 x 60 x 18 mm on a plate of 10 mm), 31 % for crossing ribs of 12
  mm on a plate of 12 mm, 22 % for a T of plates of 16 mm.
* Near the limit the warning depends on the voxel size and on the pose. The block of 40 mm on a
  plate of 20 mm warned in 4 to 6 of 10 poses, with 2, 3 and 4 mm voxels.
* The block is still a geometric estimate. Heat that flows from the block into a thin wall is
  not in it, so the true value lies mostly below it, most for a metal that conducts heat well. A
  riser sized from it is then larger than needed.
* The more sides walls join, the less surface the block has, and the more its modulus is too high.
  For a cube of 40 mm around the crossing of three plates, all of 4, 8 or 12 mm, it was 22 to 34 %
  above our solver for the poor conductor and 70 to 79 % above it for the good one; for a cube of
  48 mm and plates of 20 mm 78 % and 117 %. That of the zone was 19 to 63 % below the solver.
* Only the modulus is that of the thick part. The volume that the riser feeds stays that of the
  whole zone.
* No warning is no proof that the modulus of the zone fits its thick part.

All quantities are SI.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Final

import edt
import numpy as np
from numpy.typing import ArrayLike, NDArray

from mrfoundry.analysis.edt_field import (
    EDT_ROUNDING_EPS_OFFSET,
    EDT_ROUNDING_EPS_PER_VOXEL,
    DistanceField,
)
from mrfoundry.analysis.hot_spots import (
    _OFFSETS,
    _STRUCTURE_26,
    HotSpot,
    HotSpotAnalysis,
    _body_grid,
    _steepest_ascent_codes,
    _zone_names,
    zone_list_text,
)
from mrfoundry.analysis.modulus import (
    MODULUS_FOR_RISER_UNKNOWN_QUANTITY,
    MODULUS_UNRESOLVED_WALLS_QUANTITY,
    MODULUS_UNRESOLVED_WALLS_ZONES_QUANTITY,
    RegionModulus,
    _finer_or_automatic,
    _region_moduli,
    shape_factor_modulus_m,
    surface_contact_gap_m,
    with_least_riser_modulus,
    without_riser_modulus,
)
from mrfoundry.core.limit_text import outside_limit_texts
from mrfoundry.core.validity import RuleWarning, ValidityRange, WarningCode
from mrfoundry.geometry.surface_mesh import SurfaceMesh
from mrfoundry.mesh.fill_check import UNRESOLVED_SURFACE_TOLERANCE, VOLUME_DEVIATION_RTOL
from mrfoundry.mesh.resolution import EDT_THREADS
from mrfoundry.mesh.surface_attribution import SurfaceAttribution, attribute_label_arrays
from mrfoundry.mesh.volume_attribution import VolumeAttribution, attribute_volumes
from mrfoundry.native import climb_to_covered, cover_with_spheres

__all__ = [
    "MAX_BLOCK_MODULUS_RATIO",
    "ZONE_BLOCK_MODULUS_QUANTITY",
    "ZONE_BLOCK_ZONES_QUANTITY",
    "ZonesAndBlocks",
    "attribute_zones_and_blocks",
    "block_moduli",
    "block_modulus_warning",
    "blocks_modulus_warning",
    "lost_metal_share",
    "names_riser_modulus",
    "riser_modulus_unknown",
    "unresolved_walls_zones_warning",
    "with_riser_moduli",
    "zone_blocks",
]

_Box = tuple[slice, ...]

CORE_LEVEL: Final = 0.5
"""Where the core ends, as a fraction of the way from the largest neck radius to the radius of
the hot spot (module docstring, "The block")."""

WALL_SLOPE: Final = 0.25
"""Slope of the distance field below which a place counts as the middle of a wall or a bar
(module docstring, "The block"). It is 1 in front of a flat face and 0 in the middle of a wall."""

SPHERE_LEVELS: Final = 6
"""Radii at which the inscribed spheres of the core are taken. Each sphere is drawn with the
next smaller one, so its radius is low by at most ``(1 - CORE_LEVEL) r / 5``, 10 % of ``r``.
Step 3 adds what they miss: 12 radii changed the moduli by up to 0.2 %."""

_IN_DOUBT: Final = 2
_COVERED: Final = 3
"""Values of :func:`~mrfoundry.native.cover_with_spheres`; 0 is outside."""

MAX_BLOCK_MODULUS_RATIO: Final = 1.1
"""Largest modulus of the block, as a multiple of the modulus of the zone, without a warning.
Our own choice, well above the 4.1 % that plain solids reach (module docstring); not a physical
constant."""

ZONE_BLOCK_ZONES_QUANTITY: Final = "zone_block_zones"
"""Quantity of the one warning for the thick parts of many zones
(:data:`~mrfoundry.analysis.hot_spots.MAX_SEPARATE_ZONE_WARNINGS`); its value is the largest
excess of the modulus of a thick part over that of its zone, as a fraction."""

ZONE_BLOCK_MODULUS_QUANTITY: Final = "zone_block_modulus"
"""Quantity name of the warning that the thick part of a zone has a clearly higher modulus than
the zone; its value is the modulus of the thick part, in meters, and its range ends at
:data:`MAX_BLOCK_MODULUS_RATIO` times that of the zone."""


def zone_blocks(analysis: HotSpotAnalysis) -> NDArray[np.int32]:
    """The label of its zone for every voxel of the block of a zone, and 0 everywhere else
    (module docstring, "The block")."""
    from scipy import ndimage  # heavy: keep it off the import path of the CLI

    field = analysis.field
    grid = field.grid
    spacing = np.asarray(grid.spacing_m, dtype=np.float64)
    # A sphere covers a voxel whose center it misses by a quarter of a voxel diagonal: the
    # centers of the spheres are voxel centers too.
    reach_m = 0.25 * float(np.linalg.norm(spacing))
    necks_m: dict[int, float] = {}
    for neck in analysis.connections:
        for zone in (neck.zone_a, neck.zone_b):
            necks_m[zone] = max(necks_m.get(zone, 0.0), neck.neck_radius_m)

    # The core of each zone with the cells around it that a sphere can reach.
    cores: list[tuple[HotSpot, NDArray[np.float64], _Box, NDArray[np.uint8]]] = []
    covered = np.zeros(grid.shape, dtype=np.uint8)
    boxes = ndimage.find_objects(analysis.zones)
    for spot in analysis.hot_spots:
        box = boxes[spot.zone - 1]
        radius = spot.inscribed_radius_m
        neck_m = necks_m.get(spot.zone, 0.0)
        level = neck_m + CORE_LEVEL * (radius - neck_m)
        parts, _ = ndimage.label(
            (analysis.zones[box] == spot.zone) & (field.values_m[box] >= level),
            structure=_STRUCTURE_26,
        )
        peak = tuple(i - along.start for i, along in zip(spot.peak_index, box, strict=True))
        core = parts == parts[peak]
        near = _widened(_bounds(core), radius + reach_m, spacing, core.shape)
        core = core[near]
        place = _inside(box, near)
        levels_m = np.linspace(level, radius, SPHERE_LEVELS)
        # The largest sphere of each voxel of the core. The last radius can be rounded above the
        # peak, and then has no voxel.
        largest = np.zeros(core.shape, dtype=np.uint8)
        largest[core] = np.searchsorted(levels_m, field.values_m[place][core], side="right")
        cores.append((spot, levels_m + reach_m, place, largest))
        doubt = _distance_doubt(radius + reach_m, spacing)
        inside = cover_with_spheres(largest, levels_m + reach_m, spacing, doubt).reshape(core.shape)
        np.copyto(covered[place], inside, where=analysis.zones[place] == spot.zone)

    ascent = analysis.ascent
    if ascent is None:
        ascent = _steepest_ascent_codes(field, _body_grid(field))
    met = _climb(field, ascent, covered)
    # Most voxels in doubt climb into the block anyway. Where the block depends on one, the distance
    # transform decides, with the rounding it has always had.
    in_question = (met == _IN_DOUBT) & (covered == _IN_DOUBT)
    if in_question.any():
        _decide(analysis, ascent, cores, in_question, covered)
        met = _climb(field, ascent, covered)
    blocks: NDArray[np.int32] = np.where(met == _COVERED, analysis.zones, 0).astype(np.int32)
    return blocks


def _distance_doubt(distance_m: float, spacing: NDArray[np.float64]) -> float:
    """Measured bound on the relative rounding error of the square of a distance up to
    ``distance_m`` that the distance transform gives: twice that of the distance.

    The constant part is taken twice, because the edges of the voxels are rounded too: over very
    short distances the error reached 96 % of the bound with it taken once.
    """
    voxels = distance_m / float(spacing.min())
    eps = float(np.finfo(np.float32).eps)  # the type in which the transform computes
    return 2.0 * eps * (2.0 * EDT_ROUNDING_EPS_OFFSET + EDT_ROUNDING_EPS_PER_VOXEL * voxels)


def _decide(
    analysis: HotSpotAnalysis,
    ascent: NDArray[np.uint8],
    cores: list[tuple[HotSpot, NDArray[np.float64], _Box, NDArray[np.uint8]]],
    in_question: NDArray[np.bool_],
    covered: NDArray[np.uint8],
) -> None:
    """Set ``covered`` of the voxels ``in_question`` by the distance transform.

    The rounding of the transform depends on the box of cells that it gets. Every box here is
    therefore the one that a search with transforms alone takes: first the spheres of the smallest
    radius around the whole core, then each larger radius around the voxels that do not climb to
    those.
    """
    grid = analysis.field.grid
    spacing = np.asarray(grid.spacing_m, dtype=np.float64)
    asked = [core for core in cores if in_question[core[2]].any()]
    first = np.zeros(grid.shape, dtype=np.uint8)
    for spot, reaches_m, place, largest in asked:
        held = _within(largest > 0, float(reaches_m[0]), grid.spacing_m)
        first[place][held & (analysis.zones[place] == spot.zone)] = _COVERED
    left = grid.mask & (_climb(analysis.field, ascent, first) != _COVERED)
    for spot, reaches_m, place, largest in asked:
        here = in_question[place] & (analysis.zones[place] == spot.zone)
        if not here.any():
            continue
        held = here & (first[place] == _COVERED)
        rest = left[place] & (analysis.zones[place] == spot.zone)
        for i in _radii_in_question(largest, reaches_m, here & rest, spacing):
            reach = float(reaches_m[i])
            centers = largest > i
            # Only the voxels that a sphere can reach, and only the centers that reach them.
            near = _widened(_bounds(centers), reach, spacing, largest.shape)
            if not rest[near].any():
                continue
            near = _inside(near, _bounds(rest[near]))
            wide = _widened(near, reach, spacing, largest.shape)
            held[wide] |= (here & rest)[wide] & _within(centers[wide], reach, grid.spacing_m)
        covered[place][here] = np.where(held[here], _COVERED, 0)


def _radii_in_question(
    largest: NDArray[np.uint8],
    reaches_m: NDArray[np.float64],
    here: NDArray[np.bool_],
    spacing: NDArray[np.float64],
) -> list[int]:
    """Which spheres above the smallest radius can hold a voxel of ``here``, by their number.

    All of them when the search would look at more pairs of a voxel and a center than there are
    cells: the distance transforms that it can save cost less then.
    """
    cells = np.argwhere(here)
    if not len(cells):
        return []
    centers = np.argwhere(largest)
    of_center = largest[tuple(centers.T)]
    radii = range(1, int(of_center.max()))
    if len(cells) * len(centers) > largest.size:
        return list(radii)
    limit_m2 = reaches_m**2 + _distance_doubt(float(reaches_m[-1]), spacing) * reaches_m[-1] ** 2
    found: set[int] = set()
    for cell in cells:
        away_m2 = np.sum(((centers - cell) * spacing) ** 2, axis=1)
        close = away_m2 <= limit_m2[-1]
        found.update(
            i for i in radii if np.any((of_center[close] > i) & (away_m2[close] <= limit_m2[i]))
        )
    return sorted(found)


def _climb(
    field: DistanceField, ascent: NDArray[np.uint8], covered: NDArray[np.uint8]
) -> NDArray[np.uint8]:
    """What every voxel of the solid meets on its steepest ascent before the middle of a wall:
    the largest value of ``covered``, on the shape of the grid, and 0 outside the solid.

    The way never leaves the zone: it stays in one basin of the watershed.
    """
    spacing = np.asarray(field.grid.spacing_m, dtype=np.float64)
    return climb_to_covered(
        np.ascontiguousarray(field.values_m, dtype=np.float64),
        np.ascontiguousarray(field.grid.mask, dtype=bool),
        ascent,
        np.linalg.norm(np.array(_OFFSETS, dtype=np.float64) * spacing, axis=1),
        WALL_SLOPE,
        covered,
    ).reshape(field.grid.shape)


def _bounds(cells: NDArray[np.bool_]) -> _Box:
    """The smallest box around the true cells."""
    box: list[slice] = []
    for axis in range(cells.ndim):
        held = np.flatnonzero(cells.any(axis=tuple(i for i in range(cells.ndim) if i != axis)))
        box.append(slice(int(held[0]), int(held[-1]) + 1))
    return tuple(box)


def _inside(outer: _Box, inner: _Box) -> _Box:
    """The box ``inner``, given in the cells of the box ``outer``, in the cells around it."""
    return tuple(
        slice(o.start + i.start, o.start + i.stop) for o, i in zip(outer, inner, strict=True)
    )


def _widened(box: _Box, by_m: float, spacing: NDArray[np.float64], shape: tuple[int, ...]) -> _Box:
    """``box`` with all cells up to ``by_m`` around it, inside ``shape``."""
    more = [int(by_m / h) + 1 for h in spacing]
    return tuple(
        slice(max(0, along.start - m), min(size, along.stop + m))
        for along, m, size in zip(box, more, shape, strict=True)
    )


def _within(
    centers: NDArray[np.bool_], reach_m: float, spacing_m: tuple[float, float, float]
) -> NDArray[np.bool_]:
    """The cells at most ``reach_m`` from one of ``centers``."""
    # Compared as float64: a plain float would be rounded to the float32 of the distances.
    distance = edt.edt(
        np.ascontiguousarray(~centers),
        anisotropy=spacing_m,
        black_border=False,
        parallel=EDT_THREADS,
    )
    within: NDArray[np.bool_] = np.asarray(distance <= np.float64(reach_m))
    return within


@dataclass(frozen=True)
class ZonesAndBlocks:
    """The surface and the volume of the casting split among the zones, and among their blocks."""

    block_labels: NDArray[np.int32]
    """The label of its zone in the block of a zone, a label above all zones in the rest of the
    solid."""
    zone_surface: SurfaceAttribution
    block_surface: SurfaceAttribution
    zone_volumes: VolumeAttribution
    block_volumes: VolumeAttribution


def attribute_zones_and_blocks(
    analysis: HotSpotAnalysis, surface: SurfaceMesh | ArrayLike
) -> ZonesAndBlocks:
    """Split the surface and the volume among the zones and among the blocks, each in one pass.

    The metal around the blocks has a label of its own, so a block gets no surface and no volume
    from the skin of the wall next to it. The volumes of the zones and of the blocks are always
    taken the same way.
    """
    grid = analysis.field.grid
    blocks = zone_blocks(analysis)
    rest = max((spot.zone for spot in analysis.hot_spots), default=0) + 1
    blocks[(blocks == 0) & (analysis.zones != 0)] = rest
    labels = (analysis.zones, blocks)
    zone_surface, block_surface = attribute_label_arrays(
        grid, labels, surface, contact_gap_m=surface_contact_gap_m(surface)
    )
    zone_volumes, block_volumes = attribute_volumes(grid, labels, surface)
    return ZonesAndBlocks(blocks, zone_surface, block_surface, zone_volumes, block_volumes)


def block_moduli(
    analysis: HotSpotAnalysis,
    surface: SurfaceMesh | ArrayLike,
    parts: ZonesAndBlocks | None = None,
) -> tuple[RegionModulus, ...]:
    """Modulus ``V/A`` of the block of every zone, in the order of the zone labels.

    The cooling area is the casting surface next to the block. The cut between the block and the
    rest of its zone is not cooling surface, like a neck.

    Args:
        analysis: Result of :func:`~mrfoundry.analysis.hot_spots.find_hot_spots`.
        surface: The closed surface mesh of the casting, or its triangles.
        parts: A precomputed :func:`attribute_zones_and_blocks` of both.
    """
    if parts is None:
        parts = attribute_zones_and_blocks(analysis, surface)
    return _region_moduli(
        analysis.field.grid,
        parts.block_labels,
        [spot.zone for spot in analysis.hot_spots],
        surface,
        parts.block_surface,
        parts.block_volumes,
        with_far_surface=False,
    )


def lost_metal_share(analysis: HotSpotAnalysis, modulus: RegionModulus) -> float:
    """The share of the volume of a zone that its voxels do not hold, 0 when they hold more.

    It is a net share: voxels that stick out of the thick part make up for metal without a voxel, so
    it can be below the share of the walls that the grid loses."""
    dx, dy, dz = analysis.field.grid.spacing_m
    if modulus.volume_m3 <= 0.0:
        return 0.0
    return max(0.0, 1.0 - modulus.voxel_count * dx * dy * dz / modulus.volume_m3)


def with_riser_moduli(
    analysis: HotSpotAnalysis,
    moduli: Sequence[RegionModulus],
    blocks: Sequence[RegionModulus],
) -> tuple[RegionModulus, ...]:
    """The zone ``moduli`` with the best modulus for a riser that the grid gives in their warning
    about walls that it does not resolve (issue #2528).

    That is the largest of three: the modulus of the zone without the far surface of these walls,
    that of its block (``blocks``, :func:`block_moduli`), and a third of the inscribed radius ``r``
    of its hot spot. A convex body that holds a ball of radius ``r`` has ``V/A >= r/3``: ``V`` is
    the sum of the pyramids from the center of the ball to the pieces of the surface, and none is
    lower than ``r``. The third one matters where the roots of many thin ribs, which lie near the
    voxels, count as cooling surface of the block.

    A zone where more than :data:`~mrfoundry.mesh.fill_check.VOLUME_DEVIATION_RTOL` of the metal has
    no voxel gets no such modulus (:func:`~mrfoundry.analysis.modulus.without_riser_modulus`). All
    this metal counts for the block, but only the part of its surface near the voxels, so the values
    say nothing: the block of a housing with 72 % of its metal lost had a modulus three times too
    large, and that of a cube full of ribs with 37 % lost one that was too small.
    """
    names = _zone_names(analysis)
    result = []
    for spot, modulus, block, name in zip(analysis.hot_spots, moduli, blocks, names, strict=True):
        if riser_modulus_unknown(analysis, modulus):
            result.append(
                without_riser_modulus(
                    modulus,
                    lost_metal_share(analysis, modulus),
                    name,
                    finer_possible=analysis.field.finer_possible,
                )
            )
            continue
        least_m = shape_factor_modulus_m(spot.inscribed_radius_m, "sphere")
        if block.modulus_m is not None:
            least_m = max(least_m, block.modulus_m)
        result.append(with_least_riser_modulus(modulus, least_m))
    return tuple(result)


def names_riser_modulus(modulus: RegionModulus) -> bool:
    """Whether the warning of the zone about unresolved walls names a modulus for a riser.

    After :func:`with_riser_moduli` it is not below that of the block. The warning about the block
    would then repeat it or name a smaller one, and call it usually safe, although it can be far too
    small beside such walls."""
    return any(
        w.quantity == MODULUS_UNRESOLVED_WALLS_QUANTITY and w.value is not None
        for w in modulus.warnings
    )


def riser_modulus_unknown(analysis: HotSpotAnalysis, modulus: RegionModulus) -> bool:
    """Whether the grid loses so much metal of the zone in walls that it does not resolve that it
    gives no modulus for a riser; that of the block is then no basis either."""
    lost_walls = any(
        w.quantity in (MODULUS_UNRESOLVED_WALLS_QUANTITY, MODULUS_FOR_RISER_UNKNOWN_QUANTITY)
        for w in modulus.warnings
    )
    return lost_walls and lost_metal_share(analysis, modulus) > VOLUME_DEVIATION_RTOL


_RISER_ADVICE: Final = (
    "and can freeze after a riser sized from the zone modulus; size it from the thick part's "
    "modulus: usually safe, but can be larger than needed, much larger if walls join on several "
    "sides; feed the whole zone; the grid divides thinner parts between zones, so its volume can "
    "be too small or too large"
)
"""End of both warnings. Short, because the assistant cuts a stored text after 500 characters. How
the grid divides the metal between zones: issues #2209 and #2518."""


def block_modulus_warning(
    zone: int, zone_modulus_m: float | None, block_modulus_m: float | None
) -> RuleWarning | None:
    """The warning that the block of ``zone`` has a modulus more than
    :data:`MAX_BLOCK_MODULUS_RATIO` times that of the zone, or ``None``."""
    if zone_modulus_m is None or block_modulus_m is None or zone_modulus_m <= 0.0:
        return None
    limit_m = MAX_BLOCK_MODULUS_RATIO * zone_modulus_m
    if block_modulus_m <= limit_m:
        return None
    more_text, limit_text = outside_limit_texts(
        (block_modulus_m / zone_modulus_m - 1.0) * 100.0,
        (MAX_BLOCK_MODULUS_RATIO - 1.0) * 100.0,
        side="above",
        value_spec=".0f",
        limit_spec=".0f",
    )
    return RuleWarning(
        code=WarningCode.OUT_OF_RANGE,
        quantity=ZONE_BLOCK_MODULUS_QUANTITY,
        value=block_modulus_m,
        valid_range=ValidityRange(min=0.0, max=limit_m, unit="m"),
        message=(
            f"the modulus of zone {zone}, {zone_modulus_m * 1e3:.2f} mm, includes its "
            f"thinner parts (walls, bars or a taper): the thick part alone has about "
            f"{block_modulus_m * 1e3:.2f} mm, {more_text} % more (the program warns above "
            f"{limit_text} %), {_RISER_ADVICE}"
        ),
    )


def blocks_modulus_warning(moduli_m: Mapping[int, tuple[float, float]]) -> RuleWarning:
    """The one warning for all zones of ``moduli_m``: for the label of every zone that has the
    warning of :func:`block_modulus_warning`, the modulus of the zone and that of its block.

    It does not list the moduli of the thick parts; each zone keeps its own warning with its value.
    """
    excess = {zone: block_m / zone_m - 1.0 for zone, (zone_m, block_m) in moduli_m.items()}
    worst = max(excess, key=lambda zone: excess[zone])
    more_text, limit_text = outside_limit_texts(
        excess[worst] * 100.0,
        (MAX_BLOCK_MODULUS_RATIO - 1.0) * 100.0,
        side="above",
        value_spec=".0f",
        limit_spec=".0f",
    )
    return RuleWarning(
        code=WarningCode.OUT_OF_RANGE,
        quantity=ZONE_BLOCK_ZONES_QUANTITY,
        value=excess[worst],
        valid_range=ValidityRange(min=0.0, max=MAX_BLOCK_MODULUS_RATIO - 1.0, unit="1"),
        message=(
            f"the moduli of {len(excess)} zones ({zone_list_text(list(excess))}) include their "
            "thinner parts (walls, bars or a taper): the thick part alone has a modulus more than "
            f"{limit_text} % higher, up to {more_text} % in zone {worst}, {_RISER_ADVICE}"
        ),
    )


def unresolved_walls_zones_warning(
    moduli: Iterable[RegionModulus], *, finer_possible: bool
) -> RuleWarning:
    """The one warning for all zones of ``moduli`` that warn about walls that the grid does not
    resolve.

    It does not list the moduli for the risers; each zone keeps its own warning with its value.
    """
    excess: dict[int, float] = {}
    without: list[int] = []
    for modulus in moduli:
        for warning in modulus.warnings:
            if warning.quantity != MODULUS_UNRESOLVED_WALLS_QUANTITY:
                continue
            if warning.value is None or not modulus.modulus_m:
                without.append(modulus.region)
            else:
                excess[modulus.region] = warning.value / modulus.modulus_m - 1.0
    zones = sorted((*excess, *without))
    limit = f"{UNRESOLVED_SURFACE_TOLERANCE:.0%}"
    cause = (
        f"more than {limit} of the cooling surface of each is on walls that the voxel grid does "
        "not resolve, and a thick part beside them freezes later than V/A says"
    )
    named = f"the moduli V/A of {len(zones)} zones ({zone_list_text(zones)})"
    advice = _finer_or_automatic(finer_possible)
    if not excess:
        return RuleWarning(
            code=WarningCode.LOW_CONFIDENCE,
            quantity=MODULUS_UNRESOLVED_WALLS_ZONES_QUANTITY,
            message=f"size no riser from {named}: {cause}; {advice}",
        )
    worst = max(excess, key=lambda zone: excess[zone])
    none = f" (zones without one: {zone_list_text(without)})" if without else ""
    return RuleWarning(
        code=WarningCode.OUT_OF_RANGE,
        quantity=MODULUS_UNRESOLVED_WALLS_ZONES_QUANTITY,
        value=excess[worst],
        valid_range=ValidityRange(min=0.0, max=0.0, unit="1"),
        message=(
            f"{named} are too small for a riser: {cause}; size each riser from the modulus for a "
            f"riser of its zone or more{none}; that modulus is up to {excess[worst]:.0%} above V/A "
            f"(zone {worst}); beside many such walls it can be less than half of the "
            f"right one; {advice}"
        ),
    )
