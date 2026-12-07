"""Marker geometry of the hot spots: data only, no plotter."""

from __future__ import annotations

import numpy as np
import pytest

from mrfoundry.app.hot_spot_markers import (
    ZONE_COLORS_RGB,
    hot_spot_markers,
    markers_from_zones,
    zone_color_rgb,
)
from mrfoundry.geometry import t0
from mrfoundry.geometry.surface_mesh import SurfaceMesh
from mrfoundry.workflow import (
    FeedingZone,
    FeedingZoneAnalysis,
    analyze_casting_model,
    analyze_hot_spots,
)

_H = 0.0025
_BOXES = (
    ((0.0, 0.0, 0.0), (0.1, 0.1, 0.1)),
    ((0.1, 0.04, 0.04), (0.2, 0.06, 0.06)),
    ((0.2, 0.02, 0.02), (0.26, 0.08, 0.08)),
)


@pytest.fixture(scope="module")
def dumbbell() -> FeedingZoneAnalysis:
    mesh = t0.boxes_union_mesh(_BOXES)
    surface = SurfaceMesh.from_arrays(mesh.vertices, mesh.faces, merge_vertices=False)
    return analyze_hot_spots(analyze_casting_model(surface, _H), surface)


def test_one_marker_per_zone_in_meters_with_the_inscribed_radius(
    dumbbell: FeedingZoneAnalysis,
) -> None:
    markers = hot_spot_markers(dumbbell)

    assert len(dumbbell.zones) >= 2
    assert len(markers) == len(dumbbell.zones)
    for marker, zone in zip(markers.markers, dumbbell.zones, strict=True):
        assert marker.zone == zone.zone
        assert marker.center_m == zone.position_m
        assert marker.radius_m == zone.inscribed_radius_m
        assert marker.label == str(zone.zone)
        bounds = marker.sphere.bounds
        for axis in range(3):
            low, high = bounds[2 * axis], bounds[2 * axis + 1]
            assert (low + high) / 2 == pytest.approx(zone.position_m[axis], abs=1e-7)
            assert (high - low) / 2 <= zone.inscribed_radius_m * (1 + 1e-6)
        # The poles are on the sphere, so the extent along the polar axis is the radius.
        polar_extent = max(bounds[2 * axis + 1] - bounds[2 * axis] for axis in range(3))
        assert polar_extent / 2 == pytest.approx(zone.inscribed_radius_m, rel=1e-6)


def test_sphere_is_the_peak_radius_around_the_position_and_is_not_clipped() -> None:
    # Documented behavior: the radius is the peak value, not the field at the position, so
    # the sphere may reach outside the casting. A zone near a face shows it.
    zone = FeedingZone(
        zone=1,
        position_m=(0.018, 0.018, 0.018),
        index=(7, 7, 7),
        inscribed_radius_m=0.02,
        prominence_m=None,
        volume_m3=1e-4,
        modulus_m=None,
        cooling_area_m2=0.01,
        contact_area_m2=0.0,
        shape_factor=None,
    )
    marker = markers_from_zones([zone]).markers[0]

    assert marker.radius_m == 0.02
    assert marker.sphere.bounds[0] < 0.0  # reaches about 2 mm past the face at 0


def test_label_and_center_points_match_the_zones(dumbbell: FeedingZoneAnalysis) -> None:
    markers = hot_spot_markers(dumbbell)

    expected = np.array([zone.position_m for zone in dumbbell.zones])
    np.testing.assert_array_equal(markers.label_points_m, expected)
    assert markers.label_texts == [str(zone.zone) for zone in dumbbell.zones]
    centers = markers.center_points()
    assert centers.n_points == len(dumbbell.zones)
    assert list(centers.point_data["zone"]) == [zone.zone for zone in dumbbell.zones]


def test_cores_only_on_request(dumbbell: FeedingZoneAnalysis) -> None:
    assert hot_spot_markers(dumbbell).core_points_m.shape == (0, 3)
    assert hot_spot_markers(dumbbell).core_points().n_points == 0

    markers = hot_spot_markers(dumbbell, include_cores=True)
    expected = np.array([spot.core_centroid_m for spot in dumbbell.hot_spots.hot_spots])
    np.testing.assert_array_equal(markers.core_points_m, expected)
    assert markers.core_points().n_points == len(dumbbell.zones)


def test_colors_are_distinct_per_zone_and_repeat_after_the_palette() -> None:
    first = [zone_color_rgb(zone) for zone in range(1, len(ZONE_COLORS_RGB) + 1)]
    assert len(set(first)) == len(ZONE_COLORS_RGB)
    assert all(0.0 <= channel <= 1.0 for color in first for channel in color)
    assert zone_color_rgb(len(ZONE_COLORS_RGB) + 1) == first[0]
    with pytest.raises(ValueError, match="start at 1"):
        zone_color_rgb(0)


def test_markers_from_zones_match_the_analysis_markers(dumbbell: FeedingZoneAnalysis) -> None:
    cores = {spot.zone: spot.core_centroid_m for spot in dumbbell.hot_spots.hot_spots}

    plain = markers_from_zones(iter(dumbbell.zones))
    with_cores = markers_from_zones(dumbbell.zones, cores)

    for built, expected in (
        (plain, hot_spot_markers(dumbbell)),
        (with_cores, hot_spot_markers(dumbbell, include_cores=True)),
    ):
        assert len(built) == len(expected)
        for got, want in zip(built.markers, expected.markers, strict=True):
            assert (got.zone, got.center_m, got.radius_m, got.label) == (
                want.zone,
                want.center_m,
                want.radius_m,
                want.label,
            )
            assert got.color_rgb == want.color_rgb
            assert got.core_centroid_m == want.core_centroid_m
            assert got.sphere.n_points == want.sphere.n_points


def test_markers_from_zones_partial_cores_and_unknown_label(
    dumbbell: FeedingZoneAnalysis,
) -> None:
    first = dumbbell.zones[0]
    markers = markers_from_zones(dumbbell.zones, {first.zone: (1.0, 2.0, 3.0)})
    assert markers.markers[0].core_centroid_m == (1.0, 2.0, 3.0)
    assert all(m.core_centroid_m is None for m in markers.markers[1:])
    assert markers_from_zones([]).label_points_m.shape == (0, 3)

    with pytest.raises(ValueError, match="not zones"):
        markers_from_zones(dumbbell.zones, {999: (0.0, 0.0, 0.0)})
