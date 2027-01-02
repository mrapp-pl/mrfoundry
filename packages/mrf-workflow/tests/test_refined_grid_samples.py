"""The finer grid that an analysis chooses by itself gives no warning about the surface samples.

The user cannot act on such a warning, because the program chose the grid.
"""

from __future__ import annotations

import math

import pytest

from mrfoundry.geometry import t0
from mrfoundry.mesh.surface_attribution import _SurfaceSamples
from mrfoundry.workflow.distance_analysis import REFINED_GRID_CELLS


@pytest.mark.parametrize(("voxels_across_wall", "fits"), [(16, True), (4, False)])
def test_the_samples_suffice_for_a_plate(voxels_across_wall: int, fits: bool) -> None:
    """A plate that fills a grid of so many cells. Larger samples than a voxel give the warning."""
    spacing_m = 0.001
    side_m = round(math.sqrt(REFINED_GRID_CELLS / voxels_across_wall)) * spacing_m
    plate = t0.plate(voxels_across_wall * spacing_m, side_m, side_m)
    samples = _SurfaceSamples.of(plate.mesh.triangles_m, spacing_m)
    assert (samples.edge_m == spacing_m) is fits
