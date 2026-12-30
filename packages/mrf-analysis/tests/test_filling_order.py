"""The order of filling on a voxel grid: times, axes, last places and warnings.

The rules of the flow are tested in ``mrf-native``. All flows and areas are fictitious.
"""

import json
import math
from dataclasses import replace

import numpy as np
import pytest
from numpy.typing import NDArray

from mrfoundry.analysis.fill_order import (
    FILL_FALL_QUANTITY,
    FILL_FLAT_QUANTITY,
    FILL_INGATES_QUANTITY,
    FILL_JET_QUANTITY,
    FILL_JET_UNKNOWN_QUANTITY,
    FILL_REFUSED_QUANTITY,
    FILL_UNREACHED_QUANTITY,
    MAX_JET_HEIGHT_RATIO,
    MIN_HEIGHT_TO_WIDTH,
    FillIngate,
    FillOrder,
    fill_order,
)
from mrfoundry.mesh import VoxelGrid

H = 0.01
FLOW = 1e-4  # one voxel of 1 cm3 in 0.01 s
UP = (0.0, 0.0, 1.0)


def grid(mask: NDArray[np.bool_], spacing_m: tuple[float, float, float] = (H, H, H)) -> VoxelGrid:
    return VoxelGrid(mask=np.pad(mask, 1), origin_m=(1.0, -2.0, 3.0), spacing_m=spacing_m)


def at(cells: VoxelGrid, voxel: tuple[int, int, int], area_m2: float | None = None) -> FillIngate:
    """An ingate at the center of a voxel, counted without the empty layer around the mask."""
    x, y, z = (float(cells.centers_m(i)[voxel[i] + 1]) for i in range(3))
    return FillIngate((x, y, z), area_m2)


def quantities(order: FillOrder) -> set[str]:
    return {warning.quantity for warning in order.warnings}


def two_chambers() -> NDArray[np.bool_]:
    """Two chambers of 2 x 1 voxels, 4 high, joined in the top layer only."""
    mask = np.ones((5, 1, 4), dtype=bool)
    mask[2, 0, :3] = False
    return mask


def test_the_times_follow_from_the_volume_and_the_flow() -> None:
    cells = grid(two_chambers())
    order = fill_order(cells, UP, FLOW, [at(cells, (0, 0, 0))])
    time_s = order.fill_time_s[1:-1, 1, 1:-1]
    np.testing.assert_allclose(time_s[0], [0.01, 0.03, 0.05, 0.145], rtol=1e-12)
    np.testing.assert_allclose(time_s[4], [0.07, 0.09, 0.11, 0.145], rtol=1e-12)
    assert np.isnan(order.fill_time_s[~cells.mask]).all()
    assert not order.fill_time_s.flags.writeable
    assert order.poured_volume_m3 == pytest.approx(17e-6)
    assert order.end_time_s == pytest.approx(0.17)
    faster = fill_order(cells, UP, 2 * FLOW, [at(cells, (0, 0, 0))])
    np.testing.assert_allclose(faster.fill_time_s, order.fill_time_s / 2, rtol=1e-12)


@pytest.mark.parametrize("axis", [0, 1, 2])
@pytest.mark.parametrize("sign", [1.0, -1.0])
def test_every_mold_top_gives_the_same_filling(axis: int, sign: float) -> None:
    base = grid(two_chambers())
    expected = fill_order(base, UP, FLOW, [at(base, (0, 0, 0))])

    def turned[T: np.generic](array: NDArray[T]) -> NDArray[T]:
        moved = np.moveaxis(array, 2, axis)
        return moved if sign > 0 else np.flip(moved, axis)

    cells = grid(turned(two_chambers()))
    start = np.zeros((5, 1, 4), dtype=bool)
    start[0, 0, 0] = True
    i, j, k = (int(n) for n in np.argwhere(turned(start))[0])
    up = [0.0, 0.0, 0.0]
    up[axis] = sign
    order = fill_order(cells, up, FLOW, [at(cells, (i, j, k))])
    np.testing.assert_allclose(order.fill_time_s, turned(expected.fill_time_s), rtol=1e-12)
    assert order.up == tuple(up)
    assert order.largest_fall_m == pytest.approx(expected.largest_fall_m)


def test_the_height_of_a_fall_counts_along_the_mold_top() -> None:
    spacing_m = (0.01, 0.02, 0.005)
    cells = grid(two_chambers(), spacing_m)
    order = fill_order(cells, UP, FLOW, [at(cells, (0, 0, 0))])
    assert order.largest_fall_m == pytest.approx(3 * 0.005)
    # Volumes count the real size of a voxel: 1 cm3 again.
    assert order.fill_time_s[1, 1, 1] == pytest.approx(0.01)


def test_the_ingate_goes_to_the_nearest_metal() -> None:
    cells = grid(two_chambers())
    given = FillIngate((1.0 + 3.6 * H, -2.0 + 1.5 * H, 3.0 + 1.6 * H))  # in the wall between
    (placed,) = fill_order(cells, UP, FLOW, [given]).ingates
    assert placed.voxel == (4, 1, 1)
    assert placed.distance_m == pytest.approx(math.hypot(0.9, 0.1) * H)


def test_nearest_metal_is_that_of_a_plain_search() -> None:
    rng = np.random.default_rng(4)
    for _ in range(50):
        cells = grid(rng.random((4, 5, 6)) > 0.8, (0.01, 0.007, 0.02))
        if not cells.mask.any():
            continue
        point = rng.uniform(-0.05, 0.15, 3) + np.array(cells.origin_m)
        centers = np.stack(
            np.meshgrid(*(cells.centers_m(i) for i in range(3)), indexing="ij"), axis=-1
        )
        best = np.linalg.norm(centers[cells.mask] - point, axis=1).min()
        ingate = FillIngate((float(point[0]), float(point[1]), float(point[2])))
        (placed,) = fill_order(cells, UP, FLOW, [ingate]).ingates
        assert cells.mask[placed.voxel]
        assert placed.distance_m == pytest.approx(best)


def test_the_last_places_are_the_separate_tops() -> None:
    mask = np.ones((7, 1, 12), dtype=bool)
    mask[2:5, 0, 6:] = False  # two towers on one block: 2 wide each
    cells = grid(mask)
    order = fill_order(cells, UP, FLOW, [at(cells, (0, 0, 0))])
    total = 7 * 6 + 4 * 6
    assert len(order.last_places) == 2
    for place, x in zip(order.last_places, (1.5, 6.5), strict=True):
        assert abs(place.point_m[0] - (1.0 + x * H)) <= 1.01 * H
        assert place.point_m[2] == pytest.approx(3.0 + 12.5 * H)
        # Above 90 % of 66 voxels: the middles of the layers at 60 and 64.
        assert place.volume_m3 == pytest.approx(4e-6)
        assert place.poured_share == pytest.approx((total - 2) / total)


def test_a_quiet_upright_casting_has_no_warning() -> None:
    cells = grid(np.ones((4, 2, 8), dtype=bool))
    order = fill_order(cells, UP, FLOW, [at(cells, (0, 0, 0), 1e-3)], gravity_m_per_s2=9.81)
    assert order.warnings == ()


def test_several_ingates_divide_the_flow_and_warn() -> None:
    cells = grid(np.ones((4, 1, 4), dtype=bool))
    ends = [at(cells, (0, 0, 0)), at(cells, (3, 0, 0))]
    order = fill_order(cells, UP, FLOW, ends)
    assert [ingate.flow_share for ingate in order.ingates] == [0.5, 0.5]
    (warning,) = [w for w in order.warnings if w.quantity == FILL_INGATES_QUANTITY]
    assert warning.value == 2.0
    assert "equally" in warning.message
    ends = [replace(ends[0], area_m2=3e-4), replace(ends[1], area_m2=1e-4)]
    order = fill_order(cells, UP, FLOW, ends)
    assert [ingate.flow_share for ingate in order.ingates] == pytest.approx([0.75, 0.25])
    (warning,) = [w for w in order.warnings if w.quantity == FILL_INGATES_QUANTITY]
    assert "in proportion to their areas" in warning.message


@pytest.mark.parametrize(("layer", "warns"), [(0, False), (1, False), (2, True)])
def test_metal_that_falls_more_than_a_voxel_warns(layer: int, warns: bool) -> None:
    cells = grid(np.ones((2, 1, 4), dtype=bool))
    order = fill_order(cells, UP, FLOW, [at(cells, (0, 0, layer))])
    assert order.largest_fall_m == pytest.approx(layer * H)
    assert (FILL_FALL_QUANTITY in quantities(order)) is warns


@pytest.mark.parametrize(("height", "warns"), [(1, True), (5, True), (6, False), (9, False)])
def test_a_flat_casting_warns(height: int, warns: bool) -> None:
    cells = grid(np.ones((9, 3, height), dtype=bool))  # 6 / 9 is the limit itself
    order = fill_order(cells, UP, FLOW, [at(cells, (0, 0, 0))])
    found = [w for w in order.warnings if w.quantity == FILL_FLAT_QUANTITY]
    assert bool(found) is warns
    if warns:
        assert found[0].value == pytest.approx(height / 9)
        assert found[0].valid_range is not None
        assert found[0].valid_range.min == MIN_HEIGHT_TO_WIDTH


def test_a_fast_ingate_warns_by_the_height_of_its_jet() -> None:
    cells = grid(np.ones((4, 1, 10), dtype=bool))
    # u = 0.5 m/s, H = 0.1 m, g = 10 m/s2: S = 0.25 / 2 = 0.125; at 1 m/s it is 0.5.
    slow = [at(cells, (0, 0, 0), 2e-4)]
    order = fill_order(cells, UP, FLOW, slow, gravity_m_per_s2=10.0)
    assert FILL_JET_QUANTITY not in quantities(order)
    order = fill_order(cells, UP, 2 * FLOW, slow, gravity_m_per_s2=10.0)
    (warning,) = [w for w in order.warnings if w.quantity == FILL_JET_QUANTITY]
    assert warning.value == pytest.approx(0.5)
    assert warning.valid_range is not None
    assert warning.valid_range.max == MAX_JET_HEIGHT_RATIO
    # The areas of two ingates add up, so both together have the velocity of the slow one.
    both = [at(cells, (0, 0, 0), 2e-4), at(cells, (3, 0, 0), 2e-4)]
    order = fill_order(cells, UP, 2 * FLOW, both, gravity_m_per_s2=10.0)
    assert FILL_JET_QUANTITY not in quantities(order)
    # No message tells the velocity.
    assert all("m/s" not in w.message for w in order.warnings)


@pytest.mark.parametrize(("area", "gravity"), [(None, 9.81), (1e-3, None), (None, None)])
def test_an_ingate_velocity_that_is_not_known_is_said(
    area: float | None, gravity: float | None
) -> None:
    cells = grid(np.ones((4, 2, 8), dtype=bool))
    order = fill_order(cells, UP, FLOW, [at(cells, (0, 0, 0), area)], gravity_m_per_s2=gravity)
    assert quantities(order) == {FILL_JET_UNKNOWN_QUANTITY}


def test_metal_out_of_reach_is_said_and_has_no_time() -> None:
    mask = np.ones((5, 1, 4), dtype=bool)
    mask[3, 0, :] = False  # a second body of 4 voxels beside one of 12
    cells = grid(mask)
    order = fill_order(cells, UP, FLOW, [at(cells, (0, 0, 0))])
    assert np.isnan(order.fill_time_s[5, 1, 1:5]).all()
    (warning,) = [w for w in order.warnings if w.quantity == FILL_UNREACHED_QUANTITY]
    assert warning.value == pytest.approx(0.25)
    assert "25 %" in warning.message
    assert order.poured_volume_m3 == pytest.approx(12e-6)


def test_metal_without_room_is_said() -> None:
    mask = np.ones((5, 1, 4), dtype=bool)
    mask[3, 0, :] = False
    cells = grid(mask)
    order = fill_order(cells, UP, FLOW, [at(cells, (0, 0, 0)), at(cells, (4, 0, 0))])
    # Half of the metal goes to each: 4 voxels are full after 8, 12 after 24. 8 find no room.
    (warning,) = [w for w in order.warnings if w.quantity == FILL_REFUSED_QUANTITY]
    assert warning.value == pytest.approx(8 / 24)
    assert order.poured_volume_m3 == pytest.approx(24e-6)
    assert np.isfinite(order.fill_time_s[cells.mask]).all()


def test_a_coarse_grid_says_how_much_its_last_places_hold() -> None:
    cells = grid(np.ones((4, 4, 4), dtype=bool))
    order = fill_order(cells, UP, FLOW, [at(cells, (0, 0, 0))])
    # The middle of the top layer is at 87.5 %: the layer is taken whole, a quarter of the metal.
    assert order.last_places_share == pytest.approx(0.25)
    fine = grid(np.ones((4, 4, 20), dtype=bool))
    order = fill_order(fine, UP, FLOW, [at(fine, (0, 0, 0))])
    assert order.last_places_share == pytest.approx(0.1)


def test_the_later_place_comes_first_wherever_it_is() -> None:
    mask = np.ones((7, 2, 40), dtype=bool)
    mask[2:5] = False
    mask[2:5, :, :20] = True
    mask[:2, :, 39] = False  # the first tower is one layer lower
    spacing_m = (0.01, 0.02, 0.005)
    cells = grid(mask, spacing_m)
    order = fill_order(cells, UP, FLOW, [at(cells, (0, 0, 0))])
    first, second = order.last_places
    assert first.poured_share > second.poured_share
    # The tops of the towers, in the real size of the voxels and with the empty layer around.
    assert abs(first.point_m[0] - (1.0 + 7 * 0.01)) <= 0.0051
    assert abs(first.point_m[1] - (-2.0 + 2 * 0.02)) <= 0.0101
    assert first.point_m[2] == pytest.approx(3.0 + 40.5 * 0.005)
    assert second.point_m[2] == pytest.approx(3.0 + 39.5 * 0.005)


def test_metal_without_room_counts_in_the_last_share() -> None:
    mask = np.ones((3, 1, 40), dtype=bool)
    mask[1] = False
    mask[2, 0, 20:] = False  # a tower of 40 beside one of 20, half of the metal to each
    cells = grid(mask)
    order = fill_order(cells, UP, FLOW, [at(cells, (0, 0, 0)), at(cells, (2, 0, 0))])
    # 80 voxels poured, 60 in the casting. The last 8 of the pour fill the last 4 of the tall one.
    (place,) = order.last_places
    assert place.volume_m3 == pytest.approx(4e-6)
    assert order.last_places_share == pytest.approx(4 / 80)


@pytest.mark.parametrize(
    ("up", "height_m"), [((1.0, 0.0, 0.0), 0.12), ((0.0, 1.0, 0.0), 0.10), (UP, 0.09)]
)
def test_the_jet_is_measured_against_the_height_along_the_mold_top(
    up: tuple[float, float, float], height_m: float
) -> None:
    cells = grid(np.ones((12, 5, 18), dtype=bool), (0.01, 0.02, 0.005))
    # u and g are chosen so that S is the limit for a height of 0.095 m.
    velocity = math.sqrt(MAX_JET_HEIGHT_RATIO * 2 * 10.0 * 0.095)
    order = fill_order(
        cells, up, FLOW, [at(cells, (0, 0, 0), FLOW / velocity)], gravity_m_per_s2=10.0
    )
    assert (FILL_JET_QUANTITY in quantities(order)) is (height_m < 0.095)
    # Widest is always 0.12 m but for x up, where it is 0.10 m.
    widest_m = 0.10 if up[0] else 0.12
    flat = height_m / widest_m < MIN_HEIGHT_TO_WIDTH
    assert (FILL_FLAT_QUANTITY in quantities(order)) is flat


def test_one_voxel_is_its_own_last_place() -> None:
    cells = grid(np.ones((1, 1, 1), dtype=bool))
    order = fill_order(cells, UP, FLOW, [at(cells, (0, 0, 0))])
    (place,) = order.last_places
    assert place.volume_m3 == pytest.approx(1e-6)


def test_the_provenance_is_json_and_says_what_was_given() -> None:
    cells = grid(two_chambers())
    order = fill_order(cells, UP, FLOW, [at(cells, (0, 0, 0), 1e-4)], gravity_m_per_s2=9.81)
    record = json.loads(json.dumps(order.to_provenance()))
    assert (record["method"], record["method_version"]) == ("level_pools", "1")
    assert record["approximate"] is True
    assert record["flow_m3_per_s"] == FLOW
    assert record["ingates"][0]["voxel"] == [1, 1, 1]
    assert len(record["warnings"]) == len(order.warnings) > 0


def test_wrong_arguments_are_refused() -> None:
    cells = grid(two_chambers())
    ingate = at(cells, (0, 0, 0))
    with pytest.raises(ValueError, match="flow_m3_per_s must be positive"):
        fill_order(cells, UP, 0.0, [ingate])
    with pytest.raises(TypeError, match="flow_m3_per_s"):
        fill_order(cells, UP, True, [ingate])
    with pytest.raises(ValueError, match="gravity_m_per_s2 must be positive"):
        fill_order(cells, UP, FLOW, [ingate], gravity_m_per_s2=-9.81)
    with pytest.raises(ValueError, match="along an axis"):
        fill_order(cells, (0.0, 0.6, 0.8), FLOW, [ingate])
    with pytest.raises(ValueError, match="other than zero"):
        fill_order(cells, (0.0, 0.0, 0.0), FLOW, [ingate])
    with pytest.raises(ValueError, match="at least one ingate"):
        fill_order(cells, UP, FLOW, [])
    with pytest.raises(ValueError, match="for every ingate or for none"):
        fill_order(cells, UP, FLOW, [ingate, at(cells, (4, 0, 0), 1e-4)])
    with pytest.raises(ValueError, match="point_m must be finite"):
        fill_order(cells, UP, FLOW, [FillIngate((math.nan, 0.0, 0.0))])
    with pytest.raises(ValueError, match="too small for this casting"):
        fill_order(cells, UP, 1e-320, [ingate])
    with pytest.raises(ValueError, match="too large"):
        fill_order(cells, UP, FLOW, [replace(ingate, area_m2=1e308)] * 2)
    with pytest.raises(ValueError, match="too far"):
        fill_order(cells, UP, FLOW, [FillIngate((1e200, 0.0, 0.0))])
    with pytest.raises(ValueError, match="no voxel lies inside"):
        fill_order(grid(np.zeros((2, 2, 2), dtype=bool)), UP, FLOW, [ingate])
