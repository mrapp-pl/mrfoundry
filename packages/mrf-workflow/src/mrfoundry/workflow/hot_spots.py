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
the necks, all warnings of both steps (rule 11), the time of each stage and a
JSON-serializable provenance record with the names and versions of both methods. Nothing
is stored: the ``.mrcast`` schema has no place for zones yet (a schema change, ADR 0011
follow-ups).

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
thresholds with a source; until then no threshold is applied to ``k``.

All quantities are SI.
"""

from __future__ import annotations

import math
import time
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Final

from mrfoundry.analysis.edt_field import DistanceField
from mrfoundry.analysis.hot_spots import (
    HOT_SPOT_METHOD,
    HOT_SPOT_METHOD_VERSION,
    HotSpot,
    HotSpotAnalysis,
    ZoneConnection,
    find_hot_spots,
    zone_moduli,
)
from mrfoundry.analysis.modulus import MODULUS_METHOD, MODULUS_METHOD_VERSION, RegionModulus
from mrfoundry.core.validity import RuleWarning
from mrfoundry.geometry.surface_mesh import SurfaceMesh
from mrfoundry.project import AnalysisWarning
from mrfoundry.workflow.distance_analysis import (
    CastingModelAnalysis,
    StageReporter,
    _rule_warning,
)

__all__ = [
    "STAGE_HOT_SPOTS",
    "STAGE_ZONE_MODULI",
    "FeedingZone",
    "FeedingZoneAnalysis",
    "analyze_hot_spots",
]

STAGE_HOT_SPOTS: Final = "hot_spots"
"""Timing key of finding the hot spots, the feeding zones and the necks."""

STAGE_ZONE_MODULI: Final = "zone_moduli"
"""Timing key of the moduli of the feeding zones."""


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
        volume_m3: Voxel volume of the zone.
        modulus_m: Modulus ``V/A`` of the zone; ``None`` when it is undefined (a warning
            says why).
        cooling_area_m2: Casting surface attributed to the zone.
        contact_area_m2: Area of the sections shared with neighboring zones (not cooling
            surface; counted from voxel faces).
        shape_factor: ``inscribed_radius_m / modulus_m``, the shape-factor descriptor
            ``k`` (module docstring); ``None`` without a modulus. A number for comparison
            only, not a classification.
        warnings: Warnings of the hot spot and of the zone modulus (rule 11).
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
        warnings: All warnings of the hot spots and of the zone moduli, each once, in the
            form a project stores them (rule 11). The warnings of the grid, the distance
            field and the modulus of the whole casting stay with the
            :class:`~mrfoundry.workflow.CastingModelAnalysis`.
        requested_min_prominence_m: The prominence threshold the caller gave, or ``None``
            for the default of :func:`~mrfoundry.analysis.hot_spots.find_hot_spots`.
    """

    hot_spots: HotSpotAnalysis
    moduli: tuple[RegionModulus, ...]
    zones: tuple[FeedingZone, ...]
    necks: tuple[ZoneConnection, ...]
    timings_s: Mapping[str, float]
    warnings: tuple[AnalysisWarning, ...]
    requested_min_prominence_m: float | None = None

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
            "modulus_method": MODULUS_METHOD,
            "modulus_method_version": MODULUS_METHOD_VERSION,
            "spacing_m": list(self.hot_spots.field.grid.spacing_m),
            "requested_min_prominence_m": self.requested_min_prominence_m,
            "min_prominence_m": self.min_prominence_m,
            "regional_maxima": self.hot_spots.regional_maxima,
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
        mesh: The surface mesh the distance field was computed from, in meters; its
            triangles are the cooling surface of the zones.
        min_prominence_m: Prominence a maximum needs to be a hot spot, in meters; ``None``
            for the default of :func:`~mrfoundry.analysis.hot_spots.find_hot_spots` (one
            voxel diagonal).
        report_stage: Called with :data:`STAGE_HOT_SPOTS` and :data:`STAGE_ZONE_MODULI`
            before each stage.

    Returns:
        The zones with their hot spots and moduli, the necks, the warnings and the timings.

    Raises:
        TypeError: ``source`` is neither a casting-model analysis nor a distance field.
        ValueError: ``min_prominence_m`` is negative or not finite, or the grid has no
            voxel inside the solid.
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
    if report_stage is not None:
        report_stage(STAGE_HOT_SPOTS)
    start = time.perf_counter()
    hot_spots = find_hot_spots(field, min_prominence_m=min_prominence_m)
    hot_spots_s = time.perf_counter() - start
    if report_stage is not None:
        report_stage(STAGE_ZONE_MODULI)
    start = time.perf_counter()
    moduli = zone_moduli(hot_spots, mesh.triangles_m)
    moduli_s = time.perf_counter() - start

    zones = tuple(
        _feeding_zone(spot, modulus)
        for spot, modulus in zip(hot_spots.hot_spots, moduli, strict=True)
    )
    # The unattributed-surface warning is the same for every zone (the attribution is
    # shared), so each distinct warning is listed once.
    unique = dict.fromkeys(
        (*hot_spots.warnings, *(w for modulus in moduli for w in modulus.warnings))
    )
    return FeedingZoneAnalysis(
        hot_spots=hot_spots,
        moduli=moduli,
        zones=zones,
        necks=hot_spots.connections,
        timings_s={STAGE_HOT_SPOTS: hot_spots_s, STAGE_ZONE_MODULI: moduli_s},
        warnings=tuple(_rule_warning(w) for w in unique),
        requested_min_prominence_m=min_prominence_m,
    )


def _feeding_zone(spot: HotSpot, modulus: RegionModulus) -> FeedingZone:
    if modulus.region != spot.zone:  # pragma: no cover - zone_moduli keeps the zone order
        raise RuntimeError(f"modulus of region {modulus.region} given for zone {spot.zone}")
    warnings: tuple[RuleWarning, ...] = (*spot.warnings, *modulus.warnings)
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
        volume_m3=spot.zone_volume_m3,
        modulus_m=modulus.modulus_m,
        cooling_area_m2=modulus.cooling_area_m2,
        contact_area_m2=modulus.contact_area_m2,
        shape_factor=shape_factor,
        warnings=tuple(_rule_warning(w) for w in warnings),
    )
