"""Tests of the study prototype of shrinkage and feeding.

Most tests freeze drawn cells in a chosen order, without a thermal run, so that the void can be
calculated by hand. All materials are fictitious.
"""

from __future__ import annotations

import importlib
import itertools
import sys
from collections.abc import Iterable
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from numpy.typing import NDArray

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from mrfoundry.mesh import MaterialDomain
from mrfoundry.solid import build_enthalpy_table

cases: Any = importlib.import_module("feeding_cases")
prototype: Any = importlib.import_module("feeding_prototype")
coupled: Any = importlib.import_module("feeding_coupled")
Donor, Moving, Shrinkage = prototype.Donor, prototype.Moving, prototype.Shrinkage
Model, C, R = prototype.FeedingModel, cases.CASTING, cases.RISER

BETA = 0.05
PLAIN = Shrinkage(solidification=BETA, liquid_per_k=0.0)
FLOWING = [
    (Donor.HIGHEST, Moving.SLURRY),
    (Donor.HIGHEST, Moving.LIQUID),
    (Donor.RISER_FIRST, Moving.SLURRY),
    (Donor.RISER_FIRST, Moving.LIQUID),
]
type Fractions = NDArray[np.float64]


def freeze(ids: NDArray[np.uint8], states: Iterable[Fractions], model: Any) -> Any:
    """A ledger after the solid fractions of ``states``, each on the grid of ``ids``.

    The metal starts liquid at its melting temperature.
    """
    table = build_enthalpy_table(cases.materials(0.0)["fictitious_alloy"])
    solid, liquid = table.fully_solid_enthalpy_j_per_m3, table.fully_liquid_enthalpy_j_per_m3
    assert solid is not None
    assert liquid is not None
    domain = MaterialDomain(ids, (0.0, 0.0, 0.0), (0.01, 0.01, 0.01), cases.TABLE)
    cells = np.flatnonzero(np.isin(ids, (C, R)))
    ledger = prototype.FeedingLedger(domain, table, cells, np.full(cells.size, liquid), model)
    for state in states:
        ledger.advance(solid + (1.0 - state.reshape(-1)[cells]) * (liquid - solid))
    return ledger


def in_turn(order: NDArray[np.int64], steps: int = 4) -> Iterable[Fractions]:
    """Cells of number 0 freeze first, then those of number 1, and so on."""
    for number in range(int(order.max()) + 1):
        for part in range(1, steps + 1):
            yield np.where(order < number, 1.0, np.where(order == number, part / steps, 0.0))


def void_on_grid(ledger: Any) -> Fractions:
    field = np.full(ledger.domain.shape, np.nan)
    field.reshape(-1)[ledger.cells] = ledger.open_void()
    return field


@pytest.mark.parametrize(("donor", "moving"), [*FLOWING, (Donor.BOOKKEEPING, Moving.SLURRY)])
@pytest.mark.parametrize("limit", [1.0, 0.7])
@pytest.mark.parametrize("freezing_range_k", [0.0, 50.0])
def test_the_void_of_a_closed_box_is_the_shrinkage(
    donor: Any, moving: Any, limit: float, freezing_range_k: float
) -> None:
    box = cases.blocks((C, (0, 0, 0), (6, 6, 6)))
    case = cases.mold("box", box, 0.01, 3, open_top=False)
    observer = prototype.FeedingObserver(Model(cases.SHRINKAGE, donor, moving, limit))
    cases.run(case, [observer], freezing_range_k=freezing_range_k)
    ledger = observer.ledger
    # 5 % on solidification, and before that 1e-4 per kelvin over 50 K.
    expected = 216 * (1.0 - 0.95 * (1.0 - 50 * 1e-4))
    open_void, late = float(np.sum(ledger.open_void())), float(np.sum(ledger.late_void()))
    assert open_void + late == pytest.approx(expected, rel=1e-10)
    if limit == 1.0:
        assert late == pytest.approx(0.0, abs=1e-12)
    else:  # the last 30 % shrink in place, less what lies in cells that are not full
        assert 0.97 * 216 * 0.3 * BETA * 0.9 < late < 216 * 0.3 * BETA * 1.0001
    assert abs(ledger.imbalance) < 1e-10


@pytest.mark.parametrize("moving", list(Moving))
def test_a_riser_that_freezes_from_its_sides_gets_the_calculated_pipe(moving: Any) -> None:
    # A slab that is 60 wide and 80 high freezes from both sides. While the open width falls by
    # dw, the new solid needs dw * h * b / (1 - b) of liquid, and the level gives w * dh:
    # h = H * (w / W) ** (b / (1 - b)).
    width, height = 60, 80
    ids = np.full((width, 1, height), R, dtype=np.uint8)
    x = np.arange(width)
    order = np.broadcast_to(np.minimum(x, x[::-1])[:, None, None], ids.shape)
    ledger = freeze(ids, in_turn(order, 1), Model(PLAIN, Donor.HIGHEST, moving))
    metal = np.sum(1.0 - void_on_grid(ledger), axis=2)[: width // 2, 0]
    open_width = width - 2.0 * (np.arange(width // 2) + 0.5)
    expected = height * (open_width / width) ** (BETA / (1.0 - BETA))
    # The two columns that close the pipe freeze in one step, so the tip depends on the grid.
    np.testing.assert_allclose(metal[:-1], expected[:-1], rtol=4e-3)
    # The total is exact on any grid.
    assert float(np.sum(ledger.open_void())) == pytest.approx(BETA * width * height)


def test_bookkeeping_lowers_a_flat_surface() -> None:
    ids = np.full((5, 5, 20), R, dtype=np.uint8)
    ids[:, :, :8] = C
    z = np.broadcast_to(np.arange(20), ids.shape)
    ledger = freeze(ids, in_turn(z), Model(PLAIN, Donor.BOOKKEEPING))
    pipe = prototype.riser_pipe(ledger)
    assert pipe.sink_m == pytest.approx(BETA * 20 * 0.01)
    assert pipe.margin_m == pytest.approx((12 - BETA * 20) * 0.01)
    assert pipe.casting_void_m3 == 0.0


@pytest.mark.parametrize(("donor", "moving"), FLOWING)
def test_a_riser_that_runs_empty_leaves_the_rest_in_the_casting(donor: Any, moving: Any) -> None:
    ids = np.zeros((10, 10, 12), dtype=np.uint8)
    ids[:, :, :10] = C
    ids[4:6, 4:6, 10:] = R  # 8 cells for a shrinkage of 50.4
    z = np.broadcast_to(np.arange(12), ids.shape)
    ledger = freeze(ids, in_turn(z), Model(PLAIN, donor, moving))
    void = ledger.open_void()
    # Liquid only sinks away before the riser itself freezes, so the riser is empty.
    assert float(np.sum(void[ledger.riser])) == pytest.approx(8.0)
    assert float(np.sum(void[~ledger.riser])) == pytest.approx(BETA * 1008 - 8.0)


@pytest.mark.parametrize(("donor", "moving"), FLOWING)
def test_a_part_that_is_cut_off_keeps_the_shrinkage_of_its_liquid(donor: Any, moving: Any) -> None:
    ids = np.zeros((21, 5, 12), dtype=np.uint8)
    ids[:8, :, :6] = ids[13:, :, :6] = ids[8:13, 2, :2] = C
    ids[1:7, :, 6:] = R
    order = np.zeros(ids.shape, dtype=np.int64)  # the wall freezes first
    order[:8], order[13:] = 2, 2
    order[13:, :, 0] = 1  # after it the lowest layer of the boss without a riser
    ledger = freeze(ids, in_turn(order), Model(PLAIN, donor, moving))
    void = np.nan_to_num(void_on_grid(ledger))
    assert float(np.sum(void[13:])) == pytest.approx(BETA * 8 * 5 * 6)
    assert float(np.sum(void[:13, :, :6])) == pytest.approx(0.0, abs=1e-12)
    # and it lies at the top of the boss
    assert float(np.sum(void[13:, :, 5])) == pytest.approx(BETA * 8 * 5 * 6)


def test_a_boss_above_the_riser_drains_only_without_the_pressure_of_the_air() -> None:
    ids = np.zeros((11, 4, 14), dtype=np.uint8)
    ids[:4] = ids[4:7, :, :3] = C
    ids[7:, :, :3] = C
    ids[7:, :, 3:8] = R
    order = np.zeros(ids.shape, dtype=np.int64)
    in_boss = {}
    for donor in (Donor.HIGHEST, Donor.RISER_FIRST):
        void = np.nan_to_num(void_on_grid(freeze(ids, in_turn(order), Model(PLAIN, donor))))
        in_boss[donor] = float(np.sum(void[:4]))
        assert float(np.sum(void)) == pytest.approx(BETA * np.count_nonzero(ids))
    assert in_boss[Donor.RISER_FIRST] == 0.0
    assert in_boss[Donor.HIGHEST] == pytest.approx(BETA * np.count_nonzero(ids))


@pytest.mark.parametrize(("donor", "moving"), FLOWING)
def test_a_turned_or_mirrored_casting_gets_the_same_void(donor: Any, moving: Any) -> None:
    metal = cases.blocks((C, (0, 0, 0), (8, 5, 5)), (C, (8, 1, 1), (3, 3, 3)))
    metal = cases.with_riser(metal, (3.0, 2.5), 4.0, 5)
    case = cases.mold("turned", metal, 0.01, 2, open_top=True)
    ids = case.domain.material_ids

    def void(ids: NDArray[np.uint8], up_axis: int, up_sign: int) -> Fractions:
        domain = MaterialDomain(ids, (0.0, 0.0, 0.0), (0.01,) * 3, cases.TABLE)
        model = Model(cases.SHRINKAGE, donor, moving, up_axis=up_axis, up_sign=up_sign)
        observer = prototype.FeedingObserver(model)
        cases.run(cases.Case("turned", domain, True), [observer])
        return np.nan_to_num(void_on_grid(observer.ledger))

    straight = void(ids, 2, 1)
    for axes, flips in [((1, 2, 0), ()), ((2, 0, 1), (0,)), ((1, 0, 2), (1, 2))]:
        turned = np.ascontiguousarray(np.flip(ids.transpose(axes), flips))
        up_axis = axes.index(2)
        found = void(turned, up_axis, -1 if up_axis in flips else 1)
        back = np.flip(found, flips).transpose(np.argsort(axes))
        np.testing.assert_allclose(back, straight, atol=1e-9)


@pytest.mark.parametrize(("donor", "moving"), [*FLOWING, (Donor.BOOKKEEPING, Moving.SLURRY)])
def test_no_metal_is_lost_when_cells_freeze_and_melt_at_random(donor: Any, moving: Any) -> None:
    rng = np.random.default_rng(15)
    for limit, split in itertools.product(
        (1.0, 0.6), (((0, 0), (1, 1)), ((0, 0), (0.4, 0.7), (1, 1)))
    ):
        ids = np.where(rng.random((7, 6, 8)) < 0.8, C, 0).astype(np.uint8)
        ids[:, :, 5:][ids[:, :, 5:] > 0] = R
        level = np.zeros(ids.shape)
        states = []
        for _ in range(60):
            level = np.clip(level + rng.normal(0.03, 0.1, ids.shape), 0.0, 1.0)
            states.append(level.copy())
        states.append(np.ones(ids.shape))
        shrinkage = Shrinkage(BETA, 1e-4, split)
        ledger = freeze(ids, states, Model(shrinkage, donor, moving, limit))
        assert abs(ledger.imbalance) < 1e-12
        assert np.all(ledger.liquid >= -1e-15)
        total = float(np.sum(ledger.open_void() + ledger.late_void())) + ledger.booked_on_riser
        assert total == pytest.approx(BETA * ledger.cells.size, rel=1e-9)


def test_a_split_needs_all_its_points() -> None:
    with pytest.raises(ValueError, match="split must rise"):
        Shrinkage(BETA, 0.0, ((0.0, 0.0), (0.5, 1.0)))
    with pytest.raises(ValueError, match="flow_limit"):
        Model(PLAIN, flow_limit=0.0)


def test_the_coupled_run_without_removal_is_the_run_of_the_solver() -> None:
    metal = cases.with_riser(cases.blocks((C, (0, 0, 0), (6, 6, 6))), (3.0, 3.0), 6.0, 6)
    case = cases.mold("cube", metal, 0.01, 3, open_top=True)
    model = Model(Shrinkage(0.15, 0.0))  # large, so that a whole layer runs empty
    observer = prototype.FeedingObserver(model)
    result = cases.run(case, [observer])
    kept = coupled.coupled_run(case, model, remove=False)
    np.testing.assert_array_equal(kept.ledger.open_void(), observer.ledger.open_void())
    solver_s = result.solidification_time_s.reshape(-1)[kept.ledger.cells]
    # The coupled run notes the end of the step, the solver interpolates inside it.
    assert np.all(kept.solid_s - solver_s >= -1e-6)
    assert np.all(kept.solid_s - solver_s <= result.time_step.time_step_s * 1.001)
    sinking = coupled.coupled_run(case, model)
    riser = sinking.ledger.riser
    assert sinking.emptied_cells > 0
    assert np.nanmax(sinking.solid_s[riser]) < np.nanmax(kept.solid_s[riser])
    assert abs(sinking.ledger.imbalance) < 1e-10


@pytest.mark.parametrize("donor", [Donor.HIGHEST, Donor.RISER_FIRST])
@pytest.mark.parametrize("moving", list(Moving))
def test_metal_that_melts_again_opens_the_way_to_the_riser(donor: Any, moving: Any) -> None:
    ids = np.array([[[C, C, R]]], dtype=np.uint8)
    states = [[0.0, 1.0, 0.0], [0.0, 0.0, 0.0], [1.0, 0.0, 0.0], [1.0, 1.0, 0.0], [1.0, 1.0, 1.0]]
    ledger = freeze(ids, [np.array([[state]]) for state in states], Model(PLAIN, donor, moving))
    np.testing.assert_allclose(void_on_grid(ledger)[0, 0], [0.0, 0.0, 3 * BETA], atol=1e-12)


def _two_risers(which: slice = slice(None)) -> NDArray[np.uint8]:
    """Two separate columns of 10 layers of casting, one with a riser of 20 and one of 10 layers."""
    ids = np.zeros((3, 1, 30), dtype=np.uint8)
    ids[(0, 2), :, :10] = C
    ids[0, :, 10:30] = R
    ids[2, :, 10:20] = R
    return np.ascontiguousarray(ids[which])


def test_each_riser_is_measured_from_its_own_top() -> None:
    def pipe(ids: NDArray[np.uint8]) -> Any:
        height = np.broadcast_to(np.arange(ids.shape[2]), ids.shape)
        return prototype.riser_pipe(freeze(ids, in_turn(height), Model(PLAIN)))

    low, tall = pipe(_two_risers(slice(2, 3))), pipe(_two_risers(slice(0, 1)))
    both = pipe(_two_risers())
    assert low.margin_m < tall.margin_m
    assert (both.margin_m, both.sink_m) == (low.margin_m, low.sink_m)
    assert both.riser_void_m3 == pytest.approx(low.riser_void_m3 + tall.riser_void_m3)


def test_the_depth_of_a_pipe_needs_a_riser_and_a_pipe() -> None:
    ids = np.full((1, 1, 4), C, dtype=np.uint8)
    with pytest.raises(ValueError, match="needs a riser"):
        prototype.pipe_depth_m(freeze(ids, [], Model(PLAIN)), 1e-4)
    booked = freeze(np.full_like(ids, R), [], Model(PLAIN, Donor.BOOKKEEPING))
    with pytest.raises(ValueError, match="needs a riser"):
        prototype.pipe_depth_m(booked, 1e-4)


def test_inputs_without_a_physical_meaning_are_refused() -> None:
    with pytest.raises(ValueError, match="split must rise"):
        Shrinkage(BETA, 0.0, ((0.0, 0.0), (float("nan"), 0.5), (1.0, 1.0)))
    with pytest.raises(ValueError, match="no density at this superheat"):
        Shrinkage(BETA, 0.03).liquid_density(np.zeros(1), np.array([50.0]))


def test_a_coupled_run_that_would_mislead_is_refused() -> None:
    case = cases.mold("block", cases.blocks((R, (0, 0, 0), (3, 3, 3))), 0.01, 2, open_top=True)
    with pytest.raises(ValueError, match="no cell runs empty"):
        coupled.coupled_run(case, Model(PLAIN, moving=Moving.LIQUID))
    with pytest.raises(ValueError, match="needs a pipe that loses heat"):
        coupled.coupled_run(case, Model(PLAIN), top=cases.hot_top)
    with pytest.raises(RuntimeError, match="still liquid"):
        coupled.coupled_run(case, Model(PLAIN), end_time_s=1.0)


def test_the_observer_needs_a_step() -> None:
    with pytest.raises(ValueError, match="every_steps"):
        prototype.FeedingObserver(Model(PLAIN), every_steps=0)
