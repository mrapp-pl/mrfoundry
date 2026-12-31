"""The calculated filling of a casting: grid, ingates and fill times. All values are fictitious."""

from dataclasses import replace
from typing import Any, cast

import numpy as np
import pytest

from mrfoundry.analysis.fill_order import FillIngate
from mrfoundry.flow import MODEL_LIMITS, FillingSolver
from mrfoundry.geometry import t0
from mrfoundry.geometry.surface_mesh import SurfaceMesh
from mrfoundry.mesh import GeneratedVoxelGrid
from mrfoundry.workflow import (
    FillPreview,
    fill_results_bytes,
    load_fill_results,
    simulate_filling,
)
from mrfoundry.workflow.filling_simulation import _fill_times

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
    assert order.last_places[0].poured_share > 0.97
    assert 0.03 < order.last_places_share < 0.2

    limits = [w.message for w in preview.warnings if w.quantity == "fill_flow_model"]
    assert limits == [" ".join(MODEL_LIMITS)]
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
        ((0, -1, 0), (0.015, 0.030, 0.006), (5, 10, 3)),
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
    # The other part is full after half the time, and the rest of its flow finds no room.
    refused = [w for w in preview.warnings if w.quantity == "fill_order_refused_share"]
    assert [w.value for w in refused] == [pytest.approx(1 / 3, rel=1e-5)]


@pytest.mark.parametrize(
    ("ingates", "changed", "message"),
    [
        ([], {}, "at least one ingate"),
        ([FillIngate((0.0, 0.006, 0.0))], {}, "area of every ingate"),
        ([FillIngate((0.0, 0.006, 0.0), 1.0)], {}, "voxel faces, but the flat surface"),
        ([FillIngate((0.0, 0.006, 0.0), 5e-5)] * 2, {}, "covers a part of another"),
        ([FillIngate((0.0, 0.006, 1.0), 5e-5)], {}, "no surface at its point"),
        # The wrong direction: the next surface it could enter is that of the other chamber.
        ([FillIngate((0.0, 0.006, 0.0), 5e-5)], {"direction": (-1, 0, 0)}, "no surface at its"),
        ([FillIngate((0.0, 0.006, 0.0), 5e-5)], {"direction": (1, 1, 0)}, "along an axis"),
        ([FillIngate((0.0, 0.006, 0.0), 5e-5)], {"flow": 0.0}, "flow_m3_per_s"),
        ([FillIngate((0.0, 0.006, 0.0), 5e-5)], {"gravity_m_per_s2": -1.0}, "gravity_m_per_s2"),
    ],
)
def test_wrong_arguments(ingates: list[FillIngate], changed: dict[str, Any], message: str) -> None:
    with pytest.raises(ValueError, match=message):
        _simulate(_two_chambers(), *ingates, **changed)


@pytest.mark.parametrize("up", [(0.0, 0.0, -1.0), (0.0, 1.0, 0.0), (0.0, -1.0, 1e-12)])
def test_the_casting_fills_from_the_bottom_however_the_mold_lies(
    up: tuple[float, float, float],
) -> None:
    axis = int(np.argmax(np.abs(up)))
    size_m = [0.018, 0.018, 0.018]
    size_m[axis] = 0.036
    upward = up[axis] > 0.0
    point = [0.0, 0.009, 0.009]
    point[axis] = 0.0 if upward else size_m[axis]
    order = simulate_filling(
        _boxes(((0.0, 0.0, 0.0), (size_m[0], size_m[1], size_m[2]))),
        up,
        2e-5,
        [FillIngate((point[0], point[1], point[2]), 0.72e-4)],
        (1.0, 0.0, 0.0),
        gravity_m_per_s2=9.81,
        spacing_m=0.003,
    ).order
    assert order.up[axis] == (1.0 if upward else -1.0)
    assert order.ingates[0].voxel[axis] == (1 if upward else 12)
    others = tuple(i for i in range(3) if i != axis)
    level_s = np.nanmean(np.where(order.grid.mask, order.fill_time_s, 0.0), axis=others)[1:-1]
    level_s = level_s if upward else level_s[::-1]
    assert level_s[-3:].min() > 2.0 * level_s[:3].max()


def test_metal_enters_only_from_outside_the_metal() -> None:
    # A point that lies four millimeters inside the wall still means its surface.
    order = _simulate(
        _boxes(((0.0, 0.0, 0.0), (0.018, 0.018, 0.018))), FillIngate((0.004, 0.009, 0.0), 2.7e-5)
    ).order
    assert order.ingates[0].voxel[0] == 1


def test_a_gap_of_one_voxel_is_no_way_in() -> None:
    legs = _boxes(
        ((0.0, 0.0, 0.0), (0.012, 0.012, 0.024)),
        ((0.015, 0.0, 0.0), (0.027, 0.012, 0.024)),
        ((0.0, 0.0, 0.018), (0.027, 0.012, 0.024)),
    )
    with pytest.raises(ValueError, match="no surface at its point"):
        _simulate(legs, FillIngate((0.015, 0.006, 0.0), 1.8e-5))


def test_a_different_size_on_the_grid_is_said() -> None:
    preview = _simulate(
        _boxes(((0.0, 0.0, 0.0), (0.030, 0.007, 0.030))),
        FillIngate((0.0, 0.003, 0.0), 1e-5),
        spacing_m=0.005,
        flow=2e-5,
    )
    values = {w.quantity: w.value for w in preview.warnings if w.value is not None}
    layers = np.count_nonzero(preview.order.grid.mask.any(axis=(0, 2)))
    assert values["fill_flow_volume_ratio"] == pytest.approx(layers * 0.005 / 0.007)
    assert values["fill_flow_ingate_area_ratio"] == pytest.approx(2.5)


class _Scripted:
    """A solver that shows the given fills at the times 1, 2, ... of 200 samples."""

    full_time_s = 200.0

    def __init__(self, fills: dict[int, list[float]]) -> None:
        self._fills, self._now = fills, [0.0] * len(fills[1])

    def advance(self, time_s: float) -> None:
        self._now = self._fills.get(round(time_s), self._now)

    def state(self) -> Any:
        class State:
            fill = np.array(self._now)

        return State()


def test_the_first_time_and_the_time_for_good() -> None:
    # Full at once; full, empty and full again; never above one half; outside the reached metal.
    fills = {1: [0.4, 1.0, 0.0, 0.0], 2: [0.8, 0.0, 0.0, 0.0], 100: [1.0, 1.0, 0.5, 0.0]}
    first_s, full_s, end_s = _fill_times(
        cast(FillingSolver, _Scripted(fills)), np.array([True, True, True, False]), 200.0, None
    )
    assert end_s == 200.0
    np.testing.assert_allclose(first_s, [1.25, 0.5, 200.0, np.nan], rtol=1e-12)
    np.testing.assert_allclose(full_s, [1.25, 99.5, 200.0, np.nan], rtol=1e-12)


def test_a_jet_that_wets_everything_early_can_be_read_back(tmp_path: Any) -> None:
    preview = _simulate(
        _boxes(((0.0, 0.0, 0.0), (0.018, 0.018, 0.018))), FillIngate((0.0, 0.009, 0.0), 2.7e-5)
    )
    early_s = preview.order.fill_time_s * 0.3
    path = tmp_path / "fill.h5"
    path.write_bytes(
        fill_results_bytes(replace(preview, order=replace(preview.order, fill_time_s=early_s)))
    )
    results = load_fill_results(path)
    np.testing.assert_array_equal(results.fill_time_s, early_s.astype(np.float32))


def test_overlapping_bodies_are_not_counted_twice() -> None:
    first = t0.boxes_union_mesh([((0.0, 0.0, 0.0), (0.030, 0.012, 0.030))])
    second = t0.boxes_union_mesh([((0.012, 0.0, 0.0), (0.045, 0.012, 0.030))])
    both = SurfaceMesh.from_arrays(
        np.vstack([first.vertices, second.vertices]),
        np.vstack([first.faces, np.asarray(second.faces) + len(first.vertices)]),
    )
    preview = _simulate(both, FillIngate((0.0, 0.006, 0.0), 5.4e-5))
    assert preview.order.grid.inside_count == 15 * 4 * 10
    assert "fill_flow_volume_ratio" not in {w.quantity for w in preview.warnings}


def test_the_last_places_fill_for_good_after_a_jet() -> None:
    # 1.4 m/s: the jet splashes over the whole bar long before the mold is full.
    order = _simulate(
        _boxes(((0.0, 0.0, 0.0), (0.200, 0.012, 0.040))),
        FillIngate((0.0, 0.006, 0.0), 1.44e-4),
        spacing_m=0.004,
        flow=2e-4,
    ).order
    assert np.nanmax(order.fill_time_s) < 0.9 * order.end_time_s
    assert 0.1 < order.last_places_share < 0.3
