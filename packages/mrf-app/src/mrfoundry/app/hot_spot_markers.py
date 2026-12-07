"""3D marker geometry of the hot spots (no widget, no display needed).

:func:`hot_spot_markers` turns a :class:`~mrfoundry.workflow.FeedingZoneAnalysis` into
PyVista data that the viewer can add as actors: per feeding zone a sphere at the reported
hot spot position with the inscribed radius, a label point with the zone number, and
optionally the core centroid of the hot spot.

Coordinates and radii are in meters, exactly as in the result (rule 1: no conversion here).
A caller that shows the casting mesh in other units scales the markers the same way as the
mesh.

The marker colors only tell the zones apart. They carry no physical meaning.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final

import numpy as np
import pyvista as pv

from mrfoundry.analysis.hot_spots import HotSpot
from mrfoundry.workflow import FeedingZone, FeedingZoneAnalysis

__all__ = [
    "SPHERE_PHI_RESOLUTION",
    "SPHERE_THETA_RESOLUTION",
    "ZONE_COLORS_RGB",
    "HotSpotMarker",
    "HotSpotMarkers",
    "hot_spot_markers",
    "zone_color_rgb",
]

ZONE_COLORS_RGB: Final[tuple[tuple[float, float, float], ...]] = (
    (0.902, 0.624, 0.0),
    (0.337, 0.706, 0.914),
    (0.0, 0.620, 0.451),
    (0.941, 0.894, 0.259),
    (0.0, 0.447, 0.698),
    (0.835, 0.369, 0.0),
    (0.800, 0.475, 0.655),
)
"""Display colors that tell zones apart (the Okabe-Ito colorblind-safe set, without black),
red-green-blue in 0..1. A display choice, not a physical constant."""

SPHERE_THETA_RESOLUTION: Final = 24
"""Number of points around the axis of a marker sphere (display quality only)."""

SPHERE_PHI_RESOLUTION: Final = 24
"""Number of points from pole to pole of a marker sphere (display quality only)."""


def zone_color_rgb(zone: int) -> tuple[float, float, float]:
    """Color of a zone (1, 2, ...); the palette repeats after its last color."""
    if zone < 1:
        raise ValueError(f"zone labels start at 1, got {zone}")
    return ZONE_COLORS_RGB[(zone - 1) % len(ZONE_COLORS_RGB)]


@dataclass(frozen=True)
class HotSpotMarker:
    """Marker of one hot spot.

    Attributes:
        zone: Zone label of the hot spot.
        center_m: Center of the sphere: the reported hot spot position, in meters.
        radius_m: Radius of the sphere: the inscribed radius at the hot spot, in meters.
        label: Text of the zone label: the zone number.
        color_rgb: Display color of the zone, 0..1.
        sphere: The sphere as a mesh (a surface of ``radius_m`` around ``center_m``).
        core_centroid_m: Centroid of the hot spot core, in meters; ``None`` unless the
            markers were asked to include it.
    """

    zone: int
    center_m: tuple[float, float, float]
    radius_m: float
    label: str
    color_rgb: tuple[float, float, float]
    sphere: pv.PolyData
    core_centroid_m: tuple[float, float, float] | None = None


@dataclass(frozen=True)
class HotSpotMarkers:
    """All markers of a feeding zone analysis, one per zone, in the order of the zones.

    Attributes:
        markers: The markers.
    """

    markers: tuple[HotSpotMarker, ...]

    def __len__(self) -> int:
        return len(self.markers)

    @property
    def label_points_m(self) -> np.ndarray:
        """``(n, 3)`` array of the label positions (the sphere centers), in meters."""
        return _points([marker.center_m for marker in self.markers])

    @property
    def label_texts(self) -> list[str]:
        """The zone numbers as text, in the order of :attr:`label_points_m`."""
        return [marker.label for marker in self.markers]

    @property
    def core_points_m(self) -> np.ndarray:
        """``(m, 3)`` array of the core centroids, in meters; empty without cores."""
        return _points([m.core_centroid_m for m in self.markers if m.core_centroid_m is not None])

    def core_points(self) -> pv.PolyData:
        """The core centroids as a point cloud (empty without cores)."""
        return pv.PolyData(self.core_points_m)

    def center_points(self) -> pv.PolyData:
        """The sphere centers as a point cloud, with the zone number in ``"zone"``."""
        points = pv.PolyData(self.label_points_m)
        points.point_data["zone"] = np.array([m.zone for m in self.markers], dtype=np.int32)
        return points


def _points(rows: Sequence[tuple[float, float, float]]) -> np.ndarray:
    return np.array(rows, dtype=np.float64).reshape(-1, 3)


def hot_spot_markers(
    analysis: FeedingZoneAnalysis, *, include_cores: bool = False
) -> HotSpotMarkers:
    """Build the markers of a feeding zone analysis.

    Args:
        analysis: Result of :func:`mrfoundry.workflow.analyze_hot_spots`.
        include_cores: Also report the core centroid of every hot spot
            (:attr:`mrfoundry.analysis.hot_spots.HotSpot.core_centroid_m`).

    Returns:
        One marker per zone, in the order of ``analysis.zones``.

    Raises:
        ValueError: With ``include_cores``, the zones and the hot spots of the analysis do
            not match by label.
    """
    spots: dict[int, HotSpot] = {spot.zone: spot for spot in analysis.hot_spots.hot_spots}
    if include_cores and {zone.zone for zone in analysis.zones} != set(spots):
        raise ValueError("the zones and the hot spots of the analysis have different labels")
    return HotSpotMarkers(
        markers=tuple(
            _marker(zone, spots[zone.zone].core_centroid_m if include_cores else None)
            for zone in analysis.zones
        )
    )


def _marker(zone: FeedingZone, core_centroid_m: tuple[float, float, float] | None) -> HotSpotMarker:
    sphere = pv.Sphere(
        radius=zone.inscribed_radius_m,
        center=zone.position_m,
        theta_resolution=SPHERE_THETA_RESOLUTION,
        phi_resolution=SPHERE_PHI_RESOLUTION,
    )
    return HotSpotMarker(
        zone=zone.zone,
        center_m=zone.position_m,
        radius_m=zone.inscribed_radius_m,
        label=str(zone.zone),
        color_rgb=zone_color_rgb(zone.zone),
        sphere=sphere,
        core_centroid_m=core_centroid_m,
    )
