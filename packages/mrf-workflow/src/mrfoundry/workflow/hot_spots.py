"""Hot spots and feeding zones of an analyzed casting model (ADR 0011, proposed).

:func:`analyze_hot_spots` is the workflow step that follows the distance-field analysis
(:func:`~mrfoundry.workflow.analyze_casting_model`). It chains two analysis steps on the
distance field already in memory:

1. :func:`mrfoundry.analysis.hot_spots.find_hot_spots` finds the hot spots (prominent local
   maxima of the distance field), the feeding zone that drains toward each of them and the
   necks between touching zones;
2. :func:`mrfoundry.analysis.hot_spots.zone_moduli` gives the modulus ``V/A`` of every zone
   (ADR 0005, option 1), with the casting surface attributed to the zones once and the
   necks left out of the cooling area.

The result, a :class:`FeedingZoneAnalysis`, holds one :class:`FeedingZone` per hot spot,
the necks, all warnings of both steps and of the volume check below (rule 11), the time of
each stage and a JSON-serializable provenance record with the names and versions of both
methods. Nothing is stored: the ``.mrcast`` schema has no place for zones yet (a schema
change, ADR 0011 follow-ups).

Checks of the mesh and of the voxel volume
------------------------------------------

The zone moduli take their zones from the voxels, and their volume and cooling area from the
mesh, so the mesh has to be the one the distance field was computed from. For some models, and
for a mesh of another solid, the volume is a voxel count instead, and the zone moduli carry the
voxel-volume error of the grid (:mod:`mrfoundry.analysis.modulus`, "Volume" and "Accuracy").
A zone has no reference volume of its own, so the step checks the whole casting:

* Every voxel inside the solid has its center inside the mesh (the voxel fill of
  :mod:`mrfoundry.mesh.voxelization`), so the inside voxel centers lie within the bounding box
  of the mesh. A center more than half a voxel edge outside it (far beyond the sampling
  shift of the fill, a few hundredths of a voxel at most:
  :data:`mrfoundry.mesh.alignment.MAX_COORDINATE_BAND_VOXELS`) means that the mesh is
  not the one of the field, for example a different model or another unit scale; that is
  an error (``ValueError``), not a result.
* The voxel volume of all zones together is compared with the volume enclosed by the mesh,
  by :func:`~mrfoundry.analysis.hot_spots.zone_moduli` (given the volume as its
  ``reference_volume_m3``). A deviation beyond
  :data:`~mrfoundry.analysis.modulus.MODULUS_VOLUME_DEVIATION_RTOL` gives a warning with the
  quantity :data:`~mrfoundry.analysis.modulus.MODULUS_VOLUME_DEVIATION_QUANTITY` on every
  zone modulus, so on every zone and once on the analysis. For the mesh the field was
  computed from it is the same check, with the same value, as the warning of the
  whole-casting modulus of
  :func:`~mrfoundry.workflow.analyze_casting_model`, so a caller that passes only the
  distance field gets it too. It also catches a mesh of another size whose bounding box
  holds the solid voxels. A mesh that is not watertight, or a single shell that encloses
  no positive volume (inverted), cannot be checked: its volume is not the volume of a solid.
  That gives a warning with the quantity
  :data:`ZONE_REFERENCE_VOLUME_QUANTITY`, and the zones have no reference volume. In a mesh of
  several shells an inverted body counts as a body, as in the voxel fill
  (:func:`~mrfoundry.geometry.shells.find_shells`); the import warns about it.
* The zones fill the union of the bodies, but the volume enclosed by a mesh whose bodies
  overlap counts the overlap once per body. The overlap is taken off, from the volume
  fractions (:func:`~mrfoundry.analysis.modulus.region_reference_volume_m3`) or, for a voxel
  count, as the grid counts it
  (:func:`~mrfoundry.analysis.modulus.union_reference_volume_m3`), as for the reference of the
  whole-casting modulus. A distance field does not keep the count of the grid, so for a voxel
  count a mesh of several shells is filled again on the grid of the field. Where the
  triangles are not consistently oriented, so that neither the volume nor the overlap is known, or
  the grid counts more overlap than the bodies have volume, there is no reference, and a warning
  with the quantity
  :data:`~mrfoundry.analysis.modulus.MODULUS_REFERENCE_VOLUME_QUANTITY` says so.

Thin walls in a zone
--------------------

A zone also holds the thin walls and bars that drain into its hot spot, and they lower its
modulus. When the thick part of the zone alone has a clearly higher modulus, the zone warns with
the quantity :data:`~mrfoundry.analysis.zone_block.ZONE_BLOCK_MODULUS_QUANTITY`
(:mod:`mrfoundry.analysis.zone_block`). The modulus of the zone itself stays that of the whole.
When more than :data:`~mrfoundry.analysis.hot_spots.MAX_SEPARATE_ZONE_WARNINGS` zones warn, the
list of the whole casting has one warning for all of them, and every zone keeps its own. The same
holds for surface in narrow gaps between bodies that counts as contact
(:func:`~mrfoundry.analysis.hot_spots.contact_gap_zones_warning`) and for walls that the grid does
not resolve (:data:`~mrfoundry.analysis.modulus.MODULUS_UNRESOLVED_WALLS_QUANTITY`). A zone with
that warning and a modulus for its riser has no warning about its thick part: one advice for one
riser.

Modulus above the radius
------------------------

A zone that borders on other zones or bodies has less cooling surface, and its modulus can be
larger than the radius of its largest sphere (``k`` below 1). Then the zone warns with the quantity
:data:`~mrfoundry.analysis.zone_radius.ZONE_ABOVE_RADIUS_QUANTITY`
(:mod:`mrfoundry.analysis.zone_radius`), beyond the error of the radius on the grid. The modulus
does not change, and many such zones share one warning like those with thin walls.

Shape-factor descriptor
-----------------------

For every zone the result reports ``k = r / M``, the inscribed radius at the hot spot over
the zone modulus (ADR 0005, option 2, turned around). For the ideal solids ``k`` is exact
(:data:`mrfoundry.analysis.modulus.SHAPE_FACTORS`): 1 for an infinite plate, 2 for an
infinite cylinder, 3 for a sphere. A finite solid has a larger ``k``, because its end faces
add cooling area without changing the inscribed radius (a cylinder of radius ``r`` and
height ``h`` has ``k = 2 (1 + r / h)``), and a compact solid that is not a sphere can give
the same value as one (a cube also has ``k = 3``). So ``k`` is a number for comparison
only: it is not used to classify a zone. TODO(source): the plate and bar distinction per
zone (width over thickness, ``lit_risers.md``) for the feeding-distance rules needs
thresholds with a source; until then no such threshold is applied to ``k``.

Accuracy of ``k`` on the grid. The values above are those of the solids; the reported ``k``
carries two grid errors, with no warning beyond those of the inscribed radius (too few
voxels across) and of the voxel volume:

* ``r`` is the distance field at a voxel center, the peak of the zone. The field of a casting is
  the exact distance to the surface, so ``r`` is never above the true inscribed radius, and at
  most half a voxel diagonal below it, where the peak voxel center misses the center of the
  inscribed sphere. With the default bounding-box placement that is the case for a wall or a
  sphere, or the axis of a cylinder, with an even number of voxels across; with an odd number
  ``r`` is exact. So ``k`` is biased **low**, or not at all, by this error. The field of
  a casting whose separate bodies nearly touch (:mod:`mrfoundry.mesh.shell_gaps`), and one stored
  by an analysis of version 1 to 4, holds the distance to the nearest outside voxel center
  instead: it overestimates the distance to the surface by up to one voxel diagonal
  (:mod:`mrfoundry.analysis.hot_spots`, "Threshold"), so its ``r`` can be too high as well.
* The zone modulus carries the volume error of its zone: with the volume fractions only the
  place of its border to other zones, none in a casting with one zone; with a voxel count the
  voxel-volume error (see the volume check above).

So ``k`` lies between ``(1 - e/r) / (1 + d)`` and ``1 / (1 - d)`` times the ``k`` of the solid,
with ``d`` the relative volume error of the zone and ``e`` half a voxel diagonal. Measured
with the default placement, no warning in any case (sphere of radius 50 mm; cylinder of radius
20 mm and length 400 mm; plate 20 mm thick):

* 20 voxels across the inscribed sphere (``e / r = 8.7 %``): sphere ``r`` -8.8 % (0.1 % of it
  from the triangles) and ``k = 2.74`` against 3.0; cylinder ``r`` -7.1 % and ``k = 1.95``
  against 2.1; plate ``r`` -5.0 % and ``k = 1.14`` against 1.2;
* 19 voxels across: ``r`` within 0.2 % for all three, and ``k = 3.00``, 2.10 and 1.20.

The bias shrinks in proportion to the voxel size.

All quantities are SI.
"""

from __future__ import annotations

import math
import time
from collections.abc import Mapping
from dataclasses import dataclass, replace
from typing import Any, Final

import numpy as np

from mrfoundry.analysis.edt_field import DistanceField
from mrfoundry.analysis.hot_spots import (
    HOT_SPOT_METHOD,
    HOT_SPOT_METHOD_VERSION,
    HotSpot,
    HotSpotAnalysis,
    ZoneConnection,
    contact_gap_zones_warning,
    find_hot_spots,
    with_one_for_all,
    zone_moduli,
)
from mrfoundry.analysis.modulus import (
    MODULUS_CONTACT_GAPS_QUANTITY,
    MODULUS_METHOD,
    MODULUS_METHOD_VERSION,
    MODULUS_UNRESOLVED_WALLS_QUANTITY,
    RegionModulus,
    VolumeAttribution,
    region_reference_volume_m3,
    surface_contact_gap_m,
)
from mrfoundry.analysis.zone_block import (
    ZONE_BLOCK_MODULUS_QUANTITY,
    attribute_zones_and_blocks,
    block_moduli,
    block_modulus_warning,
    blocks_modulus_warning,
    names_riser_modulus,
    riser_modulus_unknown,
    unresolved_walls_zones_warning,
    with_riser_moduli,
)
from mrfoundry.analysis.zone_radius import (
    ZONE_ABOVE_RADIUS_QUANTITY,
    largest_radius_m,
    moduli_above_radius_warning,
    modulus_above_radius_warning,
)
from mrfoundry.core.limit_text import outside_limit_texts
from mrfoundry.core.validity import RuleWarning, ValidityRange, WarningCode
from mrfoundry.geometry.shells import count_shells, find_shells
from mrfoundry.geometry.surface_mesh import SurfaceMesh
from mrfoundry.mesh import GridLayout, VoxelGrid
from mrfoundry.mesh.voxelization import fill_material
from mrfoundry.project import AnalysisWarning
from mrfoundry.workflow.distance_analysis import (
    CastingModelAnalysis,
    StageReporter,
    _rule_warning,
    union_reference_volume,
    unknown_volume_warning,
)

__all__ = [
    "STAGE_HOT_SPOTS",
    "STAGE_ZONE_MODULI",
    "ZONE_REFERENCE_VOLUME_QUANTITY",
    "FeedingZone",
    "FeedingZoneAnalysis",
    "analyze_hot_spots",
]

STAGE_HOT_SPOTS: Final = "hot_spots"
"""Timing key of finding the hot spots, the feeding zones and the necks."""

STAGE_ZONE_MODULI: Final = "zone_moduli"
"""Timing key of the moduli of the feeding zones."""

ZONE_REFERENCE_VOLUME_QUANTITY: Final = "zone_moduli_reference_volume"
"""Quantity of the warning that the surface mesh encloses no positive volume, so the voxel
volume of the zones cannot be checked (module docstring)."""


@dataclass(frozen=True)
class FeedingZone:
    """One feeding zone with its hot spot and its modulus.

    Attributes:
        zone: Label of the zone (1, 2, ... in the order of decreasing inscribed radius).
        position_m: Reported position of the hot spot, in meters
            (:attr:`mrfoundry.analysis.hot_spots.HotSpot.position_m`).
        index: Voxel index of that position.
        inscribed_radius_m: Distance field at the hot spot: the radius of the largest
            inscribed sphere.
        prominence_m: Prominence of the hot spot; ``None`` for the highest hot spot of a
            connected body.
        volume_m3: Volume of the zone, the ``V`` of its modulus.
        modulus_m: Modulus ``V/A`` of the zone; ``None`` when it is undefined (a warning
            says why).
        cooling_area_m2: Casting surface attributed to the zone.
        contact_area_m2: Area of the sections shared with neighboring zones (not cooling
            surface; counted from voxel faces).
        shape_factor: ``inscribed_radius_m / modulus_m``, the shape-factor descriptor
            ``k`` (module docstring); ``None`` without a modulus. A number for comparison
            only, not a classification. The inscribed radius is low by up to half a voxel
            diagonal where the peak voxel center misses the center of the inscribed sphere,
            and on a field measured to the surface it is never high. On a field measured to
            the nearest outside voxel center it can also be high, by up to about one voxel
            diagonal, and by more next to gaps, holes and notches the grid does not resolve.
            The volume error of the modulus adds to this (module docstring,
            "Accuracy of k").
        warnings: Warnings of the hot spot, of the zone modulus and of the voxel volume of
            the casting (rule 11).
        undecided_with: Labels of the zones that a part of this zone could as well belong to, when
            it warns about it (:attr:`mrfoundry.analysis.hot_spots.HotSpot.undecided_with`).
        thick_part: Volume, cooling surface and modulus of the thick part of the zone, when the
            zone warns that it has a clearly higher modulus, or names a modulus for a riser beside
            walls that the grid does not resolve; else ``None``. In the second case the warning can
            name a higher modulus than this one.
    """

    zone: int
    position_m: tuple[float, float, float]
    index: tuple[int, int, int]
    inscribed_radius_m: float
    prominence_m: float | None
    volume_m3: float
    modulus_m: float | None
    cooling_area_m2: float
    contact_area_m2: float
    shape_factor: float | None
    warnings: tuple[AnalysisWarning, ...] = ()
    undecided_with: tuple[int, ...] = ()
    thick_part: RegionModulus | None = None

    def to_provenance(self) -> dict[str, Any]:
        """JSON-serializable record of the zone."""
        return {
            "zone": self.zone,
            "position_m": list(self.position_m),
            "index": list(self.index),
            "inscribed_radius_m": self.inscribed_radius_m,
            "prominence_m": self.prominence_m,
            "volume_m3": self.volume_m3,
            "modulus_m": self.modulus_m,
            "cooling_area_m2": self.cooling_area_m2,
            "contact_area_m2": self.contact_area_m2,
            "shape_factor": self.shape_factor,
            "warnings": [warning.model_dump(mode="json") for warning in self.warnings],
        }


@dataclass(frozen=True, eq=False)
class FeedingZoneAnalysis:
    """Hot spots, feeding zones, zone moduli and necks of a casting (:func:`analyze_hot_spots`).

    Attributes:
        hot_spots: The hot spot analysis, with the zone label array and the distance field.
        moduli: The modulus of every zone, in the order of the zone labels.
        zones: One entry per zone, in the order of the zone labels.
        necks: Necks between touching zones, sorted by their zone labels.
        timings_s: Wall-clock time of each stage in seconds (:data:`STAGE_HOT_SPOTS`,
            :data:`STAGE_ZONE_MODULI`).
        warnings: All warnings of the hot spot analysis, of the zone moduli and of the
            voxel volume of the casting (module docstring), each once, in the form a
            project stores them (rule 11). The warnings of the grid and of the distance
            field stay with the :class:`~mrfoundry.workflow.CastingModelAnalysis`; its
            warning on the voxel volume comes again here, as the zone moduli carry the same
            error, and so can its warning on too few voxels across the thinnest wall, which
            the hot spot analysis checks on the field itself (issue #983).
        voxel_volume_m3: Volume of all zones together, taken as that of each zone.
        reference_volume_m3: Volume enclosed by the surface mesh, overlaps of bodies
            counted once, or ``None`` when the mesh gives none (a warning says so).
        volumes: The volume of the casting split among the zones, and how it was taken.
        requested_min_prominence_m: The prominence threshold the caller gave, as a
            ``float``, or ``None`` for the default of
            :func:`~mrfoundry.analysis.hot_spots.find_hot_spots`.
    """

    hot_spots: HotSpotAnalysis
    moduli: tuple[RegionModulus, ...]
    zones: tuple[FeedingZone, ...]
    necks: tuple[ZoneConnection, ...]
    timings_s: Mapping[str, float]
    warnings: tuple[AnalysisWarning, ...]
    voxel_volume_m3: float
    reference_volume_m3: float | None
    volumes: VolumeAttribution
    requested_min_prominence_m: float | None = None

    @property
    def volume_deviation(self) -> float | None:
        """``(V_voxels - V_mesh) / V_mesh`` of the whole casting, or ``None`` without a
        reference volume."""
        if self.reference_volume_m3 is None:
            return None
        return (self.voxel_volume_m3 - self.reference_volume_m3) / self.reference_volume_m3

    @property
    def min_prominence_m(self) -> float:
        """The prominence threshold the hot spots were selected with."""
        return self.hot_spots.min_prominence_m

    @property
    def total_time_s(self) -> float:
        """Sum of all recorded stage times."""
        return math.fsum(self.timings_s.values())

    def to_provenance(self) -> dict[str, Any]:
        """JSON-serializable record of the methods, the parameters and the results."""
        return {
            "hot_spot_method": HOT_SPOT_METHOD,
            "hot_spot_method_version": HOT_SPOT_METHOD_VERSION,
            "body_rule": self.hot_spots.body_rule.value,
            "modulus_method": MODULUS_METHOD,
            "modulus_method_version": MODULUS_METHOD_VERSION,
            "spacing_m": list(self.hot_spots.field.grid.spacing_m),
            "requested_min_prominence_m": self.requested_min_prominence_m,
            "min_prominence_m": self.min_prominence_m,
            "regional_maxima": self.hot_spots.regional_maxima,
            "volume_method": self.volumes.method.value,
            "volume_fallback": (
                None if self.volumes.fallback is None else self.volumes.fallback.value
            ),
            "voxel_volume_m3": self.voxel_volume_m3,
            "reference_volume_m3": self.reference_volume_m3,
            "zones": [zone.to_provenance() for zone in self.zones],
            "necks": [neck.to_provenance() for neck in self.necks],
            "warnings": [warning.model_dump(mode="json") for warning in self.warnings],
            "timings_s": dict(self.timings_s),
        }


def analyze_hot_spots(
    source: CastingModelAnalysis | DistanceField,
    mesh: SurfaceMesh,
    *,
    min_prominence_m: float | None = None,
    report_stage: StageReporter | None = None,
) -> FeedingZoneAnalysis:
    """Find the hot spots and feeding zones of a casting and the modulus of every zone.

    Args:
        source: The distance-field analysis of the casting
            (:func:`~mrfoundry.workflow.analyze_casting_model`), or its distance field.
        mesh: The closed surface mesh the distance field was computed from, in meters; its
            triangles are the cooling surface of the zones, and its enclosed volume is the
            reference of the voxel-volume check (module docstring). For a field read from a
            file it also decides which bodies are separate
            (:mod:`mrfoundry.analysis.hot_spots`, "Bodies"), so it must be the mesh the field
            was computed from; the bounding-box check does not catch every other mesh.
        min_prominence_m: Prominence a maximum needs to be a hot spot, in meters; ``None``
            for the default of :func:`~mrfoundry.analysis.hot_spots.find_hot_spots` (one
            voxel diagonal).
        report_stage: Called with :data:`STAGE_HOT_SPOTS` and :data:`STAGE_ZONE_MODULI`
            before each stage.

    Returns:
        The zones with their hot spots and moduli, the necks, the warnings and the timings.

    Raises:
        TypeError: ``source`` is neither a casting-model analysis nor a distance field.
        ValueError: ``min_prominence_m`` is negative or not finite, the grid has no
            voxel inside the solid, a voxel inside the solid lies outside the bounding
            box of the mesh (the mesh is not the one of the distance field), or the voxel
            volume of a zone, or of all zones together, is not finite (issue #1600).
    """
    if isinstance(source, CastingModelAnalysis):
        field = source.analysis.field
    elif isinstance(source, DistanceField):
        field = source
    else:
        raise TypeError(
            "analyze_hot_spots takes a CastingModelAnalysis or a DistanceField, "
            f"got {type(source).__name__}"
        )
    _check_mesh_bounds(field, mesh)
    if field.surface_mesh is None:
        # A stored field: the mesh tells its bodies apart as it does for a fresh one.
        field = replace(field, surface_mesh=mesh)
    if report_stage is not None:
        report_stage(STAGE_HOT_SPOTS)
    start = time.perf_counter()
    hot_spots = find_hot_spots(field, min_prominence_m=min_prominence_m)
    hot_spots_s = time.perf_counter() - start
    if report_stage is not None:
        report_stage(STAGE_ZONE_MODULI)
    start = time.perf_counter()
    parts = attribute_zones_and_blocks(hot_spots, mesh)
    volumes = parts.zone_volumes
    reference_volume_m3, volume_warnings = _reference_volume(mesh, field.grid, volumes)
    moduli = zone_moduli(
        hot_spots,
        mesh,
        reference_volume_m3=reference_volume_m3,
        attribution=parts.zone_surface,
        volumes=volumes,
    )
    blocks = block_moduli(hot_spots, mesh, parts)
    moduli = with_riser_moduli(hot_spots, moduli, blocks)
    thick_parts: dict[int, RuleWarning] = {}
    thick_moduli_m: dict[int, tuple[float, float]] = {}
    sizing_parts: dict[int, RegionModulus] = {}
    for modulus, block in zip(moduli, blocks, strict=True):
        zone_m, block_m = modulus.modulus_m, block.modulus_m
        # One number for a riser per zone: none on a grid that cannot tell it, else that of
        # the warning about unresolved walls, which is not below that of the thick part.
        if riser_modulus_unknown(hot_spots, modulus):
            continue
        if names_riser_modulus(modulus):
            sizing_parts[modulus.region] = block
            continue
        warning = block_modulus_warning(modulus.region, zone_m, block_m)
        if warning is not None and zone_m is not None and block_m is not None:
            thick_parts[modulus.region] = warning
            thick_moduli_m[modulus.region] = (zone_m, block_m)
            sizing_parts[modulus.region] = block
    above_radius: dict[int, RuleWarning] = {}
    above_radius_m: dict[int, tuple[float, float]] = {}
    for spot, modulus in zip(hot_spots.hot_spots, moduli, strict=True):
        limit_m = largest_radius_m(spot.inscribed_radius_m, field.grid.spacing_m)
        warning = modulus_above_radius_warning(
            spot.zone, modulus.modulus_m, modulus.contact_area_m2, limit_m
        )
        if warning is not None and modulus.modulus_m is not None:
            above_radius[spot.zone] = warning
            above_radius_m[spot.zone] = (modulus.modulus_m, limit_m)
    moduli_s = time.perf_counter() - start

    zones = tuple(
        replace(
            _feeding_zone(
                spot,
                modulus,
                (
                    *volume_warnings,
                    *(own[spot.zone] for own in (thick_parts, above_radius) if spot.zone in own),
                ),
            ),
            thick_part=sizing_parts.get(spot.zone),
        )
        for spot, modulus in zip(hot_spots.hot_spots, moduli, strict=True)
    )
    # The warnings about the volume are the same for every zone (the volumes and their check are
    # shared), so each distinct warning is listed once.
    unique = dict.fromkeys(
        (
            *hot_spots.warnings,
            *with_one_for_all(
                with_one_for_all(
                    (w for modulus in moduli for w in modulus.warnings),
                    MODULUS_UNRESOLVED_WALLS_QUANTITY,
                    lambda: unresolved_walls_zones_warning(
                        moduli, finer_possible=field.finer_possible
                    ),
                ),
                MODULUS_CONTACT_GAPS_QUANTITY,
                lambda: contact_gap_zones_warning(moduli, surface_contact_gap_m(mesh)),
            ),
            *volume_warnings,
            *with_one_for_all(
                thick_parts.values(),
                ZONE_BLOCK_MODULUS_QUANTITY,
                lambda: blocks_modulus_warning(thick_moduli_m),
            ),
            *with_one_for_all(
                above_radius.values(),
                ZONE_ABOVE_RADIUS_QUANTITY,
                lambda: moduli_above_radius_warning(above_radius_m),
            ),
        )
    )
    return FeedingZoneAnalysis(
        hot_spots=hot_spots,
        moduli=moduli,
        zones=zones,
        necks=hot_spots.connections,
        timings_s={STAGE_HOT_SPOTS: hot_spots_s, STAGE_ZONE_MODULI: moduli_s},
        warnings=tuple(_rule_warning(w) for w in unique),
        # find_hot_spots has already refused a threshold that is not a finite real number.
        requested_min_prominence_m=None if min_prominence_m is None else float(min_prominence_m),
        voxel_volume_m3=volumes.attributed_volume_m3,
        reference_volume_m3=reference_volume_m3,
        volumes=volumes,
    )


def _check_mesh_bounds(field: DistanceField, mesh: SurfaceMesh) -> None:
    """Raise when an inside voxel center lies outside the mesh's bounding box (module
    docstring). The tolerance of half a voxel edge per axis is far above the sampling
    shift of the voxel fill and far below the mismatch of another model."""
    grid = field.grid
    bounds = mesh.bounds_m
    for axis in range(3):
        others = tuple(a for a in range(3) if a != axis)
        occupied = np.flatnonzero(grid.mask.any(axis=others))
        if occupied.size == 0:
            return  # find_hot_spots raises for a grid without an inside voxel.
        centers = grid.centers_m(axis)[[occupied[0], occupied[-1]]]
        tolerance = 0.5 * grid.spacing_m[axis]
        outside = float(max(bounds[0, axis] - centers[0], centers[1] - bounds[1, axis]))
        if outside > tolerance:
            outside_text, tolerance_text = outside_limit_texts(outside, tolerance, side="above")
            raise ValueError(
                f"the mesh is not the one the distance field was computed from: a voxel "
                f"inside the solid has its center {outside_text} m outside the bounding box "
                f"of the mesh along {'xyz'[axis]} (at most {tolerance_text} m, half a voxel "
                f"edge, allowed); check the model and its unit"
            )


def _reference_volume(
    mesh: SurfaceMesh, grid: VoxelGrid, volumes: VolumeAttribution
) -> tuple[float | None, tuple[RuleWarning, ...]]:
    """The reference volume of the voxel-volume check, or ``None`` with the warning that the
    mesh gives none (module docstring). The check itself is made by
    :func:`~mrfoundry.analysis.hot_spots.zone_moduli`."""
    volume = mesh.volume_m3
    if not mesh.is_watertight:
        return None, (
            RuleWarning(
                code=WarningCode.OUT_OF_RANGE,
                quantity=ZONE_REFERENCE_VOLUME_QUANTITY,
                value=volume if math.isfinite(volume) else None,
                valid_range=ValidityRange(min=0.0, max=math.inf, unit="m3"),
                message=(
                    "the zone moduli cannot be checked: the surface mesh is not watertight, "
                    "so the volume it encloses is not the volume of the solid, and the voxel "
                    "volume of the zones has no reference"
                ),
            ),
        )
    if not mesh.to_trimesh().is_winding_consistent:
        return None, (unknown_volume_warning("the zone moduli"),)
    structure = find_shells(mesh) if count_shells(mesh) > 1 else None
    if structure is not None:
        # Triangles collapsed to an edge can pass the test above.
        if structure.face_weights is None:
            return None, (unknown_volume_warning("the zone moduli"),)
        # The volume of the bodies whichever way each faces, as the voxel fill takes them: the
        # signed volume of the mesh subtracts an inverted body.
        volume = structure.material_volume_m3
    if not (math.isfinite(volume) and volume > 0.0):
        return None, (
            RuleWarning(
                code=WarningCode.OUT_OF_RANGE,
                quantity=ZONE_REFERENCE_VOLUME_QUANTITY,
                value=volume if math.isfinite(volume) else None,
                valid_range=ValidityRange(min=0.0, max=math.inf, unit="m3"),
                message=(
                    f"the zone moduli cannot be checked: the surface mesh encloses no "
                    f"positive volume ({volume!r} m3), so it is open or inverted, and the "
                    f"voxel volume of the zones has no reference"
                ),
            ),
        )
    if structure is None:
        return volume, ()
    reference_m3 = region_reference_volume_m3(volume, volumes)
    if reference_m3 is not None and reference_m3 > 0.0:
        return reference_m3, ()
    # The overlap as the grid counts it. The fill of the mesh, not the mask of the field: the
    # check has to notice another mesh.
    layout = GridLayout(
        origin_m=grid.origin_m,
        spacing_m=grid.spacing_m,
        shape=grid.shape,
        alignment=grid.alignment,
        padding_voxels=grid.padding_voxels,
    )
    filled = fill_material(mesh.triangles_m, layout, structure.face_weights)
    return union_reference_volume(
        volume,
        filled.stacked_volume_m3,
        filled.grid,
        subject="the zone moduli",
    )


def _feeding_zone(
    spot: HotSpot, modulus: RegionModulus, other_warnings: tuple[RuleWarning, ...]
) -> FeedingZone:
    if modulus.region != spot.zone:  # pragma: no cover - zone_moduli keeps the zone order
        raise RuntimeError(f"modulus of region {modulus.region} given for zone {spot.zone}")
    warnings: tuple[RuleWarning, ...] = (*spot.warnings, *modulus.warnings, *other_warnings)
    shape_factor = (
        spot.inscribed_radius_m / modulus.modulus_m
        if modulus.modulus_m is not None and modulus.modulus_m > 0.0
        else None
    )
    return FeedingZone(
        zone=spot.zone,
        position_m=spot.position_m,
        index=spot.index,
        inscribed_radius_m=spot.inscribed_radius_m,
        prominence_m=spot.prominence_m,
        volume_m3=modulus.volume_m3,
        modulus_m=modulus.modulus_m,
        cooling_area_m2=modulus.cooling_area_m2,
        contact_area_m2=modulus.contact_area_m2,
        shape_factor=shape_factor,
        warnings=tuple(_rule_warning(w) for w in warnings),
        undecided_with=spot.undecided_with,
    )
