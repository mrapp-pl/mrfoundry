"""The calculated filling of a casting: grid, ingates and fill times. All values are fictitious."""

from typing import Any

import numpy as np
import pytest

from mrfoundry.analysis.fill_order import FillIngate
from mrfoundry.flow import MODEL_LIMITS
from mrfoundry.geometry import t0
from mrfoundry.geometry.surface_mesh import SurfaceMesh
from mrfoundry.mesh import GeneratedVoxelGrid
from mrfoundry.workflow import (
    FillPreview,
    fill_results_bytes,
    load_fill_results,
    simulate_filling,
)

UP = (0.0, 0.0, 1.0)
FLOW = 6e-5


def _boxes(*boxes: tuple[tuple[float, float, float], tuple[float, float, float]]) -> SurfaceMesh:
    solid = t0.boxes_union_mesh(list(boxes))
    return SurfaceMesh.from_arrays(solid.vertices, solid.faces)


def _two_chambers() -> SurfaceMesh:
    """Two chambers joined above a rim of 30 mm."""
    return _boxes(
        ((0.0, 0.0, 0.0), (0.024, 0.012, 0.048)),
        ((0.030, 0.0, 0.0), (0.054, 0.012, 0.048)),
        ((0.0, 0.0, 0.030), (0.054, 0.012, 0.048)),
    )


def _simulate(mesh: SurfaceMesh, *ingates: FillIngate, **changed: Any) -> FillPreview:
    arguments: dict[str, Any] = {"gravity_m_per_s2": 9.81, "spacing_m": 0.003, "parallel": 2}
    direction = changed.pop("direction", (1.0, 0.0, 0.0))
    flow = changed.pop("flow", FLOW)
    return simulate_filling(mesh, UP, flow, ingates, direction, **(arguments | changed))


def test_the_second_chamber_fills_over_the_rim(tmp_path: Any) -> None:
    # 0.28 m/s in the ingate: a jet of this speed rises by 4 mm, far less than the rim.
    flow = 2e-5
    grids: list[GeneratedVoxelGrid] = []
    shares: list[float] = []
    preview = _simulate(
        _two_chambers(),
        FillIngate((0.0, 0.006, 0.0), 0.72e-4),
        flow=flow,
        on_grid=grids.append,
        on_progress=shares.append,
    )
    order = preview.order
    assert grids == [preview.generated]
    assert shares == sorted(shares)
    assert shares[-1] == 1.0
    # 4 x 2 voxels of 3 mm at the lowest edge, beside the point.
    assert order.ingates[0].center_m[0] == pytest.approx(0.0015)
    assert order.ingates[0].center_m[2] == pytest.approx(0.0015)
    assert order.ingates[0].flow_share == 1.0

    volume_m3 = 2 * 0.024 * 0.012 * 0.030 + 0.054 * 0.012 * 0.018
    assert order.poured_volume_m3 == pytest.approx(volume_m3, rel=1e-6)
    assert order.end_time_s == pytest.approx(volume_m3 / flow, rel=1e-6)
    np.testing.assert_array_equal(np.isfinite(order.fill_time_s), order.grid.mask)
    assert np.nanmin(order.fill_time_s) >= 0.0
    assert np.nanmax(order.fill_time_s) <= order.end_time_s

    x, z = (order.grid.centers_m(axis) for axis in (0, 2))
    times_s = np.nanmean(np.where(order.grid.mask, order.fill_time_s, np.nan)[:, 1:-1], axis=1)
    first = times_s[(x > 0.0) & (x < 0.024)][:, (z > 0.0) & (z < 0.030)]
    second = times_s[(x > 0.030) & (x < 0.054)][:, (z > 0.0) & (z < 0.030)]
    below_rim_s = 0.024 * 0.012 * 0.030 / flow
    assert first.mean() == pytest.approx(below_rim_s / 2, rel=0.3)
    assert second.mean() == pytest.approx(below_rim_s * 1.5, rel=0.3)
    assert order.last_places[0].poured_share > 0.9

    limits = [w.message for w in preview.warnings if w.quantity == "fill_flow_model"]
    assert limits == list(MODEL_LIMITS)
    assert "sprue" in limits[0]

    path = tmp_path / "fill.h5"
    path.write_bytes(fill_results_bytes(preview))
    results = load_fill_results(path)
    assert results.summary.method == "free_surface_flow"
    assert results.summary.largest_fall_m is None
    np.testing.assert_array_equal(results.fill_time_s, order.fill_time_s.astype(np.float32))


@pytest.mark.parametrize(
    ("direction", "point", "voxel"),
    [
        ((1, 0, 0), (0.0, 0.015, 0.0), (1, 5, 1)),
        ((-1, 0, 0), (0.030, 0.015, 0.0), (10, 5, 1)),
        ((0, 1, 0), (0.015, 0.0, 0.006), (5, 1, 3)),
        ((0, 0, 1), (0.015, 0.015, 0.0), (5, 5, 1)),
        ((0, 0, -1), (0.015, 0.015, 0.030), (5, 5, 10)),
    ],
)
def test_metal_enters_in_the_given_direction(
    direction: tuple[int, int, int], point: tuple[float, float, float], voxel: tuple[int, int, int]
) -> None:
    preview = _simulate(
        _boxes(((0.0, 0.0, 0.0), (0.030, 0.030, 0.030))),
        FillIngate(point, 9 * 0.003**2),
        direction=direction,
        flow=2e-4,
    )
    order = preview.order
    assert order.grid.shape == (12, 12, 12)
    found = order.ingates[0].voxel
    assert max(abs(a - b) for a, b in zip(found, voxel, strict=True)) <= 1
    axis = int(np.flatnonzero(direction)[0])
    assert found[axis] == voxel[axis]
    assert order.fill_time_s[found] < 0.05 * order.end_time_s
    assert order.end_time_s == pytest.approx(0.030**3 / 2e-4, rel=1e-6)


def test_voxels_are_cubes_also_when_the_model_does_not_fit() -> None:
    preview = _simulate(
        _boxes(((0.0, 0.0, 0.0), (0.0205, 0.0131, 0.0172))),
        FillIngate((0.0, 0.006, 0.0), 3e-5),
    )
    assert len(set(preview.order.grid.spacing_m)) == 1


def test_two_ingates_and_a_part_that_no_metal_reaches() -> None:
    preview = _simulate(
        _boxes(
            ((0.0, 0.0, 0.0), (0.018, 0.012, 0.018)),
            ((0.0, 0.024, 0.0), (0.018, 0.036, 0.018)),
            ((0.0, 0.048, 0.0), (0.018, 0.060, 0.018)),
        ),
        FillIngate((0.0, 0.006, 0.0), 3.6e-5),
        FillIngate((0.0, 0.030, 0.0), 1.8e-5),
    )
    order = preview.order
    assert [i.flow_share for i in order.ingates] == [pytest.approx(2 / 3), pytest.approx(1 / 3)]
    unreached = np.isnan(order.fill_time_s) & order.grid.mask
    assert unreached.sum() == 6 * 4 * 6
    assert any("no metal reaches 33 %" in w.message for w in preview.warnings)
    # The part with half the flow of the other fills last and sets the end.
    part_m3 = 0.018 * 0.012 * 0.018
    assert order.end_time_s == pytest.approx(part_m3 / (FLOW / 3), rel=1e-6)


@pytest.mark.parametrize(
    ("ingates", "changed", "message"),
    [
        ([], {}, "at least one ingate"),
        ([FillIngate((0.0, 0.006, 0.0))], {}, "area of every ingate"),
        ([FillIngate((0.0, 0.006, 0.0), 1.0)], {}, "voxel faces, but the flat surface"),
        ([FillIngate((0.0, 0.006, 0.0), 5e-5)] * 2, {}, "covers a part of another"),
        ([FillIngate((0.0, 0.006, 1.0), 5e-5)], {}, "no surface there"),
        ([FillIngate((0.0, 0.006, 0.0), 5e-5)], {"direction": (1, 1, 0)}, "along an axis"),
        ([FillIngate((0.0, 0.006, 0.0), 5e-5)], {"flow": 0.0}, "flow_m3_per_s"),
        ([FillIngate((0.0, 0.006, 0.0), 5e-5)], {"gravity_m_per_s2": -1.0}, "gravity_m_per_s2"),
    ],
)
def test_wrong_arguments(ingates: list[FillIngate], changed: dict[str, Any], message: str) -> None:
    with pytest.raises(ValueError, match=message):
        _simulate(_two_chambers(), *ingates, **changed)
