"""Gap of ``hot_spot_markers``: zones and hot spots with different labels."""

from types import SimpleNamespace
from typing import Any

import pytest

from mrfoundry.app.hot_spot_markers import hot_spot_markers
from mrfoundry.workflow import FeedingZone


def test_cores_with_mismatching_labels_raise() -> None:
    zone = FeedingZone(
        zone=1,
        position_m=(0.01, 0.01, 0.01),
        index=(1, 1, 1),
        inscribed_radius_m=0.005,
        prominence_m=None,
        volume_m3=1e-6,
        modulus_m=None,
        cooling_area_m2=0.001,
        contact_area_m2=0.0,
        shape_factor=None,
    )
    spot = SimpleNamespace(zone=2, core_centroid_m=(0.0, 0.0, 0.0))
    analysis: Any = SimpleNamespace(zones=(zone,), hot_spots=SimpleNamespace(hot_spots=(spot,)))

    with pytest.raises(ValueError, match="different labels"):
        hot_spot_markers(analysis, include_cores=True)
    assert len(hot_spot_markers(analysis)) == 1
