"""The order of filling from a surface mesh. The flow is fictitious."""

import numpy as np
import pytest

from mrfoundry.analysis.fill_order import FillIngate
from mrfoundry.geometry import t0
from mrfoundry.geometry.surface_mesh import SurfaceMesh
from mrfoundry.workflow import preview_filling

FLOW = 7.2e-5


def two_chambers() -> SurfaceMesh:
    """Two chambers 48 mm wide and 96 mm high, 12 mm thick, joined above a rim of 60 mm."""
    solid = t0.boxes_union_mesh(
        [
            ((0.0, 0.0, 0.0), (0.048, 0.012, 0.096)),
            ((0.060, 0.0, 0.0), (0.108, 0.012, 0.096)),
            ((0.0, 0.0, 0.060), (0.108, 0.012, 0.096)),
        ]
    )
    return SurfaceMesh.from_arrays(solid.vertices, solid.faces)


@pytest.mark.parametrize("parallel", [1, 3])
def test_the_second_chamber_fills_over_the_rim(parallel: int) -> None:
    preview = preview_filling(
        two_chambers(),
        (0.0, 0.0, 1.0),
        FLOW,
        [FillIngate((0.0, 0.006, 0.006))],
        spacing_m=0.003,
        parallel=parallel,
    )
    order = preview.order
    x, z = (order.grid.centers_m(axis) for axis in (0, 2))
    time_s = np.nanmax(order.fill_time_s, axis=1, initial=-1.0, where=order.grid.mask)
    first = time_s[(x > 0.0) & (x < 0.048)][:, (z > 0.0) & (z < 0.060)]
    second = time_s[(x > 0.060) & (x < 0.108)][:, (z > 0.0) & (z < 0.060)]
    # Each chamber holds 48 x 12 x 60 mm below the rim, 0.48 s at this flow; 3 mm take 0.024 s.
    assert first.min() == pytest.approx(0.012)
    assert first.max() == pytest.approx(0.468)
    assert second.min() == pytest.approx(0.492)
    assert second.max() == pytest.approx(0.948)
    assert order.largest_fall_m == pytest.approx(0.060)
    assert preview.warnings == (*preview.generated.warnings, *order.warnings)
