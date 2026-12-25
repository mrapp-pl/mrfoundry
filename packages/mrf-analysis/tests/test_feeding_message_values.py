"""A neck thinner than the hot spot behind it never reads as thick as it (issue #1765)."""

import math

import numpy as np
import pytest

from mrfoundry.analysis.edt_field import DistanceField
from mrfoundry.analysis.feeding import feeding_routes
from mrfoundry.analysis.hot_spots import find_hot_spots
from mrfoundry.mesh import VoxelGrid

H = 0.005


def _message(neck_m: float, riser_peak_m: float, far_peak_m: float, threshold_m: float) -> str:
    """The Heuvers warning of a bar with two peaks, with a riser on the first one."""
    mask = np.zeros((15, 9, 9), dtype=bool)
    mask[1:14, 1:8, 1:8] = True
    grid = VoxelGrid(mask=mask, origin_m=(0.0, 0.0, 0.0), spacing_m=(H, H, H))
    values = np.where(mask, neck_m, 0.0)
    values[4, 4, 4] = riser_peak_m
    values[10, 4, 4] = far_peak_m
    analysis = find_hot_spots(
        DistanceField(grid=grid, values_m=values), min_prominence_m=threshold_m
    )
    (riser_zone,) = (s.zone for s in analysis.hot_spots if s.inscribed_radius_m == riser_peak_m)
    (warning,) = feeding_routes(analysis, [riser_zone]).warnings
    return warning.message


@pytest.mark.parametrize(
    ("neck_m", "far_peak_m", "texts"),
    [
        (0.005, 0.0125, ("5.00", "12.50", "7.50")),
        (0.004, 0.00401, ("4.00", "4.01", "0.01")),
        (0.0049996, 0.005, ("4.9996", "5.0000", "0.0004")),
        # Both radii get the same decimals, so that their difference agrees with the deficit.
        (0.005003, 0.005004, ("5.003", "5.004", "0.001")),
        (0.004998, 0.004999, ("4.998", "4.999", "0.001")),
    ],
)
def test_a_neck_thinner_than_the_hot_spot_reads_thinner(
    neck_m: float, far_peak_m: float, texts: tuple[str, str, str]
) -> None:
    neck, peak, deficit = texts
    message = _message(neck_m, 0.02, far_peak_m, 1e-7)
    assert f"has a radius of {neck} mm against {peak} mm of hot spot" in message
    assert f"pad the necks on its route by up to {deficit} mm of radius" in message


# 4.2 mm and 13.1 mm: this float and the next one are the same number of millimeters.
@pytest.mark.parametrize("neck_m", [0.0041, 0.0042, 0.005, 0.0051, 0.0067, 0.0123, 0.0131])
def test_a_neck_one_float_thinner_than_the_hot_spot_reads_thinner(neck_m: float) -> None:
    message = _message(neck_m, 0.02, math.nextafter(neck_m, 1.0), 0.0)
    neck, peak = message.split("has a radius of ")[1].split(" of hot spot")[0].split(" against ")
    assert float(neck.removesuffix(" mm")) < float(peak.removesuffix(" mm"))
    deficit = message.split("by up to ")[1].split(" mm of radius")[0]
    assert float(deficit) > 0.0


@pytest.mark.parametrize(
    ("far_peak_m", "excess"), [(0.0125, "2.50"), (0.01001, "0.01"), (0.010004, "0.004")]
)
def test_a_thicker_farther_zone_never_reads_thicker_by_zero(far_peak_m: float, excess: str) -> None:
    message = _message(0.005, 0.01, far_peak_m, 1e-7)
    assert f"by {excess} mm, so padding the necks alone is not enough" in message
