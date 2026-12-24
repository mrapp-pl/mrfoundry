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

The numbers are our own choices for a numerical definition, not physical constants. Solids
without a thin part (a cube, plates, bars, cylinders, a sphere, a prism with angles of 60 degrees,
turned against the grid) got no warning: their block had the modulus of the zone within 0.2 %, the
prism within 2.1 %. On a block of 40 mm on a plate of 120 x 120 mm it was 1.56 to 1.63 times that
of the zone for a plate of 8 mm, 1.18 to 1.24 for 16 mm.

Compared with our solidification solver on 15 made-up castings that warn, each with a poor and a
good conductor of heat (2 mm cells), the modulus of the block was 9 % below to 23 % above the
solver. That of the zone was 6 to 34 % below it.

Limits
------

* A wall thicker than half of the thick place (its half thickness above the level of the core)
  is not split off, and a junction of walls or ribs of similar thickness has no thick part of its
  own in this sense. There is no warning then, although the modulus can be too low: by up to 32 %
  against our solver (a pad of 60 x 60 x 18 mm on a plate of 10 mm), 31 % for crossing ribs of 12
  mm on a plate of 12 mm, 22 % for a T of plates of 16 mm.
* Near the limit the warning depends on the voxel size and on the pose. With 4 mm voxels, 4 across
  the wall, the block of 40 mm on a plate of 16 mm warned in 2 of 10 poses, with 2 and 3 mm in all.
* The block is still a geometric estimate. Heat that flows from the block into a thin wall is
  not in it, so for a metal that conducts heat well the true value lies below it.
* Only the modulus is that of the thick part. The volume that the riser feeds stays that of the
  whole zone.
* No warning is no proof that the modulus of the zone fits its thick part.

All quantities are SI.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Final

import edt
import numpy as np
from numpy.typing import ArrayLike, NDArray

from mrfoundry.analysis.hot_spots import (
    _FLAT,
    _OFFSETS,
    _STRUCTURE_26,
    HotSpotAnalysis,
    _body_grid,
    _steepest_ascent_codes,
    zone_list_text,
)
from mrfoundry.analysis.modulus import RegionModulus, _region_moduli
from mrfoundry.core.limit_text import outside_limit_texts
from mrfoundry.core.validity import RuleWarning, ValidityRange, WarningCode
from mrfoundry.geometry.surface_mesh import SurfaceMesh
from mrfoundry.mesh.resolution import EDT_THREADS

__all__ = [
    "MAX_BLOCK_MODULUS_RATIO",
    "ZONE_BLOCK_MODULUS_QUANTITY",
    "ZONE_BLOCK_ZONES_QUANTITY",
    "block_moduli",
    "block_modulus_warning",
    "blocks_modulus_warning",
    "zone_blocks",
]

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

MAX_BLOCK_MODULUS_RATIO: Final = 1.1
"""Largest modulus of the block, as a multiple of the modulus of the zone, without a warning.
Our own choice, about the error of the modulus of a block against our solidification solver in a
poor conductor (9 %; module docstring), and well above the 2 % that plain solids reach; not a
physical constant."""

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

    covered = np.zeros(grid.shape, dtype=bool)
    boxes = ndimage.find_objects(analysis.zones)
    for spot in analysis.hot_spots:
        box = boxes[spot.zone - 1]
        inside = analysis.zones[box] == spot.zone
        values = field.values_m[box]
        radius = spot.inscribed_radius_m
        neck_m = necks_m.get(spot.zone, 0.0)
        level = neck_m + CORE_LEVEL * (radius - neck_m)
        parts, _ = ndimage.label(inside & (values >= level), structure=_STRUCTURE_26)
        peak = tuple(i - along.start for i, along in zip(spot.peak_index, box, strict=True))
        core = parts == parts[peak]
        # Only the cells that a sphere of the core can reach.
        margin = [int((radius + reach_m) / h) + 1 for h in grid.spacing_m]
        near = tuple(
            slice(max(0, along.start - more), along.stop + more)
            for along, more in zip(
                ndimage.find_objects(core.view(np.uint8))[0], margin, strict=True
            )
        )
        core, values = core[near], values[near]
        spheres = np.zeros(core.shape, dtype=bool)
        for sphere_m in np.linspace(level, radius, SPHERE_LEVELS):
            centers = core & (values >= sphere_m)
            if not centers.any():  # the last radius, rounded above the peak
                continue
            distance = edt.edt(
                np.ascontiguousarray(~centers),
                anisotropy=grid.spacing_m,
                black_border=False,
                parallel=EDT_THREADS,
            )
            spheres |= distance <= sphere_m + reach_m
        covered[box][near] |= spheres & inside[near]

    return np.where(_climbs_to(analysis, covered), analysis.zones, 0).astype(np.int32)


def _climbs_to(analysis: HotSpotAnalysis, covered: NDArray[np.bool_]) -> NDArray[np.bool_]:
    """Whether the steepest ascent from a voxel meets ``covered`` before the middle of a wall.

    The ascent never leaves the zone: it stays in one basin of the watershed.
    """
    field = analysis.field
    shape = field.grid.shape
    solid = np.flatnonzero(analysis.zones)
    code = _steepest_ascent_codes(field, _body_grid(field)).ravel()[solid]
    offsets = np.array([*_OFFSETS, (0, 0, 0)], dtype=np.int64)
    lengths = np.linalg.norm(offsets * np.asarray(field.grid.spacing_m), axis=1)
    lengths[-1] = np.inf  # no higher neighbor: slope 0
    strides = np.array([shape[1] * shape[2], shape[2], 1], dtype=np.int64)
    code = np.where(code == _FLAT, len(_OFFSETS), code)
    target = solid + (offsets @ strides)[code]
    values = field.values_m.ravel()
    slope = (values[target] - values[solid]) / lengths[code]
    hit = covered.ravel()[solid]
    stop = hit | (slope < WALL_SLOPE)
    # Positions in ``solid``; a stopped voxel points to itself.
    pointer = np.where(stop, np.arange(solid.size), np.searchsorted(solid, target))
    while True:
        following = pointer[pointer]
        if np.array_equal(following, pointer):
            break
        pointer = following
    result = np.zeros(values.size, dtype=bool)
    result[solid] = hit[pointer]
    return result.reshape(shape)


def block_moduli(
    analysis: HotSpotAnalysis, surface: SurfaceMesh | ArrayLike
) -> tuple[RegionModulus, ...]:
    """Modulus ``V/A`` of the block of every zone, in the order of the zone labels.

    The cooling area is the casting surface next to the block. The cut between the block and the
    rest of its zone is not cooling surface, like a neck.

    Args:
        analysis: Result of :func:`~mrfoundry.analysis.hot_spots.find_hot_spots`.
        surface: The closed surface mesh of the casting, or its triangles.
    """
    zones = [spot.zone for spot in analysis.hot_spots]
    return _region_moduli(analysis.field.grid, zone_blocks(analysis), zones, surface)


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
            f"{limit_text} %); a riser sized from the modulus of the zone can freeze before the "
            "thick part, so use the modulus of the thick part for the riser; the volume to feed "
            "stays that of the whole zone"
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
            f"{limit_text} % higher, up to {more_text} % in zone {worst}; a riser sized from the "
            "modulus of the zone can freeze before the thick part, so use the modulus of the thick "
            "part for the riser; the volume to feed stays that of the whole zone"
        ),
    )
