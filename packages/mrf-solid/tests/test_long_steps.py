"""Tests of the longer time steps in the mold (mrfoundry.solid.long_steps).

All materials are fictitious. The metal conducts about as well as a metal and the sand about as
badly as sand, so that the sand allows a step several times as long.
"""

import math
from collections.abc import Callable, Iterable
from dataclasses import dataclass, replace
from functools import partial
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from numpy.typing import NDArray

from mrfoundry.core.materials import Layer, Material, ResolvedEntry, ResolvedMaterial
from mrfoundry.mesh import MaterialCategory, MaterialDomain, MaterialEntry, MaterialTable
from mrfoundry.solid import (
    Adiabatic,
    ConductionProblem,
    Convection,
    InstantFill,
    NativeUpdateStep,
    NumpyUpdateStep,
    ObservedRun,
    ObservedStep,
    ObserverReport,
    OuterConditions,
    PrescribedTemperature,
    RunSettings,
    Side,
    SolidificationResult,
    Thermocouple,
    UpdateStep,
    conduction,
    simulate_solidification,
    solver,
)
from mrfoundry.solid.cell_box import CellBox
from mrfoundry.solid.conduction import step_limit, step_limits_by_planes
from mrfoundry.solid.long_steps import (
    LONG_STEP_TIME_SHARE,
    LongStepPlan,
    LongSteps,
    StepCounts,
    plan_long_steps,
)
from mrfoundry.solid.update_step import ThermalState

type Array = NDArray[np.float64]

METAL, RISER, SAND, CHILL = 1, 2, 3, 4
METAL_IDS = (METAL, RISER)
SPACING_M = 0.004
POUR_K, MOLD_K = 1800.0, 300.0
FILL = InstantFill(pour_temperature_k=POUR_K, mold_temperature_k=MOLD_K)
TABLE = MaterialTable(
    (
        MaterialEntry(METAL, "alloy", MaterialCategory.CASTING),
        MaterialEntry(RISER, "alloy", MaterialCategory.RISER),
        MaterialEntry(SAND, "sand", MaterialCategory.SAND),
        MaterialEntry(CHILL, "chill", MaterialCategory.CHILL),
    )
)
UNITS = {
    "density_solid_kg_per_m3": "kg/m3",
    "latent_heat_j_per_kg": "J/kg",
    "solid_fraction": "1",
    "specific_heat_j_per_kg_k": "J/(kg*K)",
    "thermal_conductivity_w_per_m_k": "W/(m*K)",
    "heat_transfer_coefficient_w_per_m2_k": "W/(m2*K)",
}


def entry(prop: str, value: float | dict[float, float], **extra: Any) -> dict[str, Any]:
    common = {
        "property": prop,
        "unit": UNITS[prop],
        "description": "Fictitious.",
        "confidence": "low",
        "origin": "literature",
        "source": {"bibtex_key": "Fixture2000", "page": "1"},
        **extra,
    }
    if isinstance(value, dict):
        return {**common, "temperature_k": list(value), "values": list(value.values())}
    valid = {"min": 0.0, "max": math.inf, "unit": UNITS[prop]}
    return {**common, "value": value, "valid_range": valid}


def material(name: str, entries: Iterable[dict[str, Any]], **fields: Any) -> ResolvedMaterial:
    given = list(entries)
    model = Material.model_validate(
        {
            "id": name,
            "description": "Fictitious material for tests, not a real one.",
            "properties": [e for e in given if "value" in e],
            "tables": [e for e in given if "values" in e],
            **fields,
        }
    )
    return ResolvedMaterial(
        model, {e.key: ResolvedEntry(e, Layer.PUBLIC, Path(f"{name}.toml")) for e in model.entries}
    )


def solid(
    density: float, capacity: dict[float, float], conductivity: dict[float, float]
) -> list[dict[str, Any]]:
    return [
        entry("density_solid_kg_per_m3", density, at_temperature_k=300.0),
        entry("specific_heat_j_per_kg_k", capacity),
        entry("thermal_conductivity_w_per_m_k", conductivity),
    ]


def materials(sand_conducts: float = 1.0) -> dict[str, ResolvedMaterial]:
    alloy = material(
        "alloy",
        [
            *solid(7000.0, {200.0: 500.0, 1700.0: 800.0, 1900.0: 850.0}, {200.0: 45.0, 1900.0: 25}),
            entry("latent_heat_j_per_kg", 2.5e5),
            entry(
                "solid_fraction", {200.0: 1.0, 1700.0: 1.0, 1750.0: 0.0, 1900.0: 0.0}, basis="mass"
            ),
        ],
        kind="alloy",
        family="cast_steel",
        thermal_model="cp_latent",
    )
    conducts = {200.0: 0.8 * sand_conducts, 800.0: 0.6 * sand_conducts, 1900.0: 1.4 * sand_conducts}
    sand = material("sand", solid(1600.0, {200.0: 800.0, 1900.0: 1200.0}, conducts), kind="mold")
    chill = material(
        "chill",
        solid(7200.0, {200.0: 480.0, 1900.0: 800.0}, {200.0: 48.0, 1900.0: 28}),
        kind="mold",
    )
    contacts = [
        material(
            f"contact_{mold}",
            [entry("heat_transfer_coefficient_w_per_m2_k", value)],
            kind="interface",
            alloy_id="alloy",
            mold_id=mold,
        )
        for mold, value in (("sand", 800.0), ("chill", 1500.0))
    ]
    return {m.id: m for m in (alloy, sand, chill, *contacts)}


def block(metal: tuple[int, int, int], sand: int) -> NDArray[np.uint8]:
    ids = np.full([n + 2 * sand for n in metal], SAND, dtype=np.uint8)
    x, y, z = (slice(sand, sand + n) for n in metal)
    ids[x, y, z] = METAL
    return ids


@dataclass(frozen=True)
class Case:
    ids: NDArray[np.uint8]
    outer: OuterConditions | None = None
    sand_conducts: float = 1.0

    def run(
        self,
        end_time_s: float = 1000.0,
        *,
        update_step: Callable[[ConductionProblem], UpdateStep] = NativeUpdateStep,
        settings: dict[str, Any] | None = None,
        **options: Any,
    ) -> SolidificationResult:
        return simulate_solidification(
            MaterialDomain(self.ids, (0.0, 0.0, 0.0), (SPACING_M,) * 3, TABLE),
            materials(self.sand_conducts),
            initial=FILL,
            settings=RunSettings(end_time_s=end_time_s, **(settings or {})),
            outer=self.outer,
            update_step=update_step,
            **options,
        )

    def problem(self) -> ConductionProblem:
        kept: list[ConductionProblem] = []

        def keep(problem: ConductionProblem) -> UpdateStep:
            kept.append(problem)
            return NativeUpdateStep(problem)

        self.run(1e-3, update_step=keep)
        return kept[0]


def closed(**given: Any) -> OuterConditions:
    """Adiabatic sides but for the given ones."""
    metal = given.pop("open_metal", None)
    sides = {**{side: Adiabatic() for side in Side}, **{Side(k): v for k, v in given.items()}}
    return OuterConditions(sides, open_metal=metal)


def with_chill() -> NDArray[np.uint8]:
    ids = block((10, 8, 6), 8)
    ids[18:21, 9:15, 9:13] = CHILL
    return ids


def with_open_riser() -> NDArray[np.uint8]:
    ids = np.full((24, 22, 20), SAND, dtype=np.uint8)
    ids[7:17, 7:15, 6:12] = METAL
    ids[9:15, 8:14, 12:20] = RISER
    return ids


BLOCK = Case(block((10, 8, 6), 8))
CASES = {
    "block": BLOCK,
    "chill": Case(with_chill()),
    "open riser": Case(with_open_riser(), closed(open_metal=Convection(60.0, 300.0, "invented"))),
    "thin plate": Case(block((16, 16, 2), 9)),
    "well conducting sand": Case(block((10, 8, 6), 8), sand_conducts=3.0),
    "side held cold": Case(block((10, 8, 6), 8)[6:], closed(x_min=PrescribedTemperature(300.0))),
}


def long_steps(result: SolidificationResult) -> dict[str, Any]:
    """What the run says about its long steps; there must be some."""
    record = result.provenance["time_step"]["long_mold_steps"]
    assert record is not None
    assert record["step_count"] > 0
    return dict(record)


def metal_heat_j(case: Case) -> float:
    """About the heat that the metal gives off, as a scale for the heat balance."""
    return float(np.isin(case.ids, METAL_IDS).sum()) * SPACING_M**3 * 7000.0 * 3e5


# --- the plan -----------------------------------------------------------------------------


@pytest.mark.parametrize("name", CASES)
def test_the_box_holds_the_metal_and_every_cell_that_needs_the_short_steps(name: str) -> None:
    case = CASES[name]
    problem = case.problem()
    plan = plan_long_steps(problem, METAL_IDS)
    assert plan is not None
    assert plan.ratio >= 3
    assert plan.ratio % 2 == 1
    around = np.ones(problem.shape, dtype=np.bool_)
    around[plan.box.slices] = False
    assert not np.isin(case.ids[around], [*METAL_IDS, CHILL]).any()
    limits_s = np.concatenate([limits for _, limits in step_limits_by_planes(problem)])
    assert np.min(limits_s[around]) >= plan.ratio * step_limit(problem).time_step_s * (1 - 1e-9)
    # One layer of sand on every side of the metal that is not a side of the grid.
    metal = np.argwhere(np.isin(case.ids, METAL_IDS))
    lowest, highest = metal.min(axis=0), metal.max(axis=0)
    assert np.all(np.array(plan.box.lower) <= np.maximum(lowest - 1, 0))
    assert np.all(np.array(plan.box.upper) >= np.minimum(highest + 2, problem.shape))


@pytest.mark.parametrize("planes_at_once", [1, 3, 8])
@pytest.mark.parametrize("name", CASES)
def test_the_plan_does_not_depend_on_the_planes_at_once(
    monkeypatch: pytest.MonkeyPatch, name: str, planes_at_once: int
) -> None:
    problem = CASES[name].problem()
    whole = plan_long_steps(problem, METAL_IDS)
    _, height, depth = problem.shape
    monkeypatch.setattr(conduction, "_LIMIT_BLOCK_CELLS", planes_at_once * height * depth)
    assert plan_long_steps(problem, METAL_IDS) == whole


def test_no_long_steps_where_they_save_too_little() -> None:
    """One layer of sand is in the box itself, and two leave nearly the whole grid in it."""
    for sand in (0, 1, 2):
        case = Case(block((12, 12, 12), sand), closed(open_metal=Convection(60.0, 300.0, "x")))
        assert plan_long_steps(case.problem(), METAL_IDS) is None
        result = case.run(5.0)
        assert result.provenance["time_step"]["long_mold_steps"] is None


def test_metal_from_side_to_side_of_the_grid_leaves_the_sand_beside_it_its_long_steps() -> None:
    """A slice of a bar: along x every layer has metal, so the box spans the grid only there."""
    ids = BLOCK.ids[8:18]
    assert plan_long_steps(Case(ids, closed()).problem(), METAL_IDS) == LongStepPlan(
        CellBox((0, 7, 7), (10, 17, 15)), 11
    )


def test_without_metal_there_is_no_plan() -> None:
    assert plan_long_steps(BLOCK.problem(), (77,)) is None


def test_the_sand_that_conducts_better_gets_a_smaller_ratio() -> None:
    plans = [
        plan_long_steps(CASES[n].problem(), METAL_IDS) for n in ("block", "well conducting sand")
    ]
    assert plans[0] is not None
    assert plans[1] is not None
    assert plans[0].ratio > plans[1].ratio


@pytest.mark.parametrize("ratio", [3, 5, 11, 75])
def test_the_steps_are_counted_as_the_run_takes_them(ratio: int) -> None:
    plan = LongStepPlan(CellBox((0, 0, 0), (1, 1, 1)), ratio)
    for steps in (1, 2, 299, 300, 301, 302, 1000, 7777, 7778, 7779):
        index = whole = around = 0
        while index < steps:
            now = plan.steps_from(index)
            assert now % 2 == 1
            assert now <= ratio
            assert now == 1 or now <= LONG_STEP_TIME_SHARE * index
            whole += now == 1
            around += now > 1
            index += now
        assert plan.count(steps) == StepCounts(whole, steps - whole, around)


# --- runs ---------------------------------------------------------------------------------


@pytest.mark.parametrize("name", CASES)
def test_the_times_are_those_of_equal_steps(name: str) -> None:
    """Within 0.1 %, which is an accuracy that the voxels are far from."""
    case = CASES[name]
    settings: dict[str, Any] = {"stop_when_solid": True}
    equal = case.run(settings={**settings, "long_mold_steps": False})
    apart = case.run(settings=settings)
    long_steps(apart)
    assert equal.provenance["time_step"]["long_mold_steps"] is None
    expected, times = equal.solidification_time_s, apart.solidification_time_s
    for ids in ([METAL], [RISER], METAL_IDS):
        cells = np.isin(case.ids, ids)
        if cells.any():
            assert np.max(times[cells]) == pytest.approx(np.max(expected[cells]), rel=1e-3)
            assert np.mean(times[cells]) == pytest.approx(np.mean(expected[cells]), rel=1e-3)
    assert {w.quantity for w in apart.warnings} == {w.quantity for w in equal.warnings}
    # No temperature leaves the range, and no heat is lost.
    last = apart.outputs[-1]
    assert np.nanmin(last.temperature_k) >= MOLD_K - 1e-6
    assert np.nanmax(last.temperature_k) <= POUR_K + 1e-6
    assert last.stored_heat_change_j == pytest.approx(
        last.outer_heat_j, abs=1e-11 * metal_heat_j(case)
    )


@pytest.mark.parametrize("name", ["chill", "open riser", "side held cold"])
def test_the_native_run_has_the_bits_of_the_numpy_run(name: str) -> None:
    case = CASES[name]
    points = [Thermocouple("sand", (0.05, 0.01, 0.01)), Thermocouple("metal", (0.05, 0.045, 0.04))]
    steps: list[Callable[[ConductionProblem], UpdateStep]] = [
        NumpyUpdateStep,
        *(partial(NativeUpdateStep, threads=n) for n in (1, 3)),
    ]
    settings = {"output_times_s": (3.0, 51.1, 67.77)}
    runs = [
        case.run(80.0, update_step=step, settings=settings, thermocouples=points) for step in steps
    ]
    assert long_steps(runs[0]) == long_steps(runs[1]) == long_steps(runs[2])
    for run in runs[1:]:
        for ours, theirs in zip(run.outputs, runs[0].outputs, strict=True):
            np.testing.assert_array_equal(ours.temperature_k, theirs.temperature_k)
            assert ours.outer_heat_j == pytest.approx(theirs.outer_heat_j, rel=1e-10, abs=1e-9)
        np.testing.assert_array_equal(run.solidification_time_s, runs[0].solidification_time_s)
        for one, other in zip(run.thermocouples, runs[0].thermocouples, strict=True):
            np.testing.assert_array_equal(one.temperature_k, other.temperature_k)


def test_a_step_without_the_split_takes_equal_steps() -> None:
    class Whole:
        name = "whole"

        def __init__(self, problem: ConductionProblem) -> None:
            self.advance = NativeUpdateStep(problem).advance

    result = BLOCK.run(80.0, update_step=Whole)
    equal = BLOCK.run(80.0, settings={"long_mold_steps": False})
    assert result.provenance["time_step"]["long_mold_steps"] is None
    np.testing.assert_array_equal(result.outputs[-1].temperature_k, equal.outputs[-1].temperature_k)


def some_times(case: Case) -> tuple[float, float]:
    """The step of a run, and a time at which its long steps have their full length."""
    problem = case.problem()
    plan = plan_long_steps(problem, METAL_IDS)
    assert plan is not None
    step_s = 0.5 * step_limit(problem).time_step_s  # the safety factor of the solver
    return step_s, (100 * plan.ratio + 200) * step_s


@pytest.mark.parametrize("name", ["block", "open riser", "side held cold"])
def test_an_output_within_a_long_step_is_the_state_of_a_run_that_ends_there(name: str) -> None:
    case = CASES[name]
    step_s, late_s = some_times(case)
    # Every place within a long step, on the end of a short step and between two.
    times = tuple(late_s + k * 0.75 * step_s for k in range(20))
    end_s = times[-1] + 30.0 * step_s
    plain = case.run(end_s)
    stored = case.run(end_s, settings={"output_times_s": times})
    np.testing.assert_array_equal(  # the output times do not change the run
        stored.outputs[-1].temperature_k, plain.outputs[-1].temperature_k
    )
    for at_s, output in zip(times, stored.outputs, strict=False):
        assert output.time_s == at_s
        assert output.stored_heat_change_j == pytest.approx(
            output.outer_heat_j, abs=1e-11 * metal_heat_j(case)
        )
        ended = case.run(at_s).outputs[-1]
        np.testing.assert_allclose(output.temperature_k, ended.temperature_k, rtol=1e-11)
        assert output.outer_heat_j == pytest.approx(ended.outer_heat_j, rel=1e-9, abs=1e-6)


def test_a_run_that_the_caller_stops_ends_its_long_step() -> None:
    """After an odd and an even number of short steps, which leave the state in either array."""
    case = CASES["side held cold"]
    point = Thermocouple("sand", (0.002, 0.002, 0.002))
    step_s, late_s = some_times(case)
    first = round(late_s / step_s)
    for steps in range(first, first + 13):
        asked = iter(range(1, steps + 1))
        stopped = case.run(
            1000.0,
            stop_requested=lambda calls=asked, n=steps: next(calls) == n,
            thermocouples=[point],
        )
        assert stopped.stopped_by_caller
        assert stopped.time_step.step_count == steps
        ended = case.run(stopped.end_time_s, thermocouples=[point])
        ours, theirs = stopped.outputs[-1], ended.outputs[-1]
        np.testing.assert_allclose(ours.temperature_k, theirs.temperature_k, rtol=1e-12)
        assert ours.outer_heat_j == pytest.approx(theirs.outer_heat_j, rel=1e-10)
        for run in (stopped, ended):
            curve = run.thermocouples[0].temperature_k
            assert curve.size == steps + 1
            assert curve[-1] == run.outputs[-1].temperature_k[0, 0, 0]


def test_a_thermocouple_in_the_sand_is_interpolated_between_the_ends_of_a_long_step() -> None:
    center = SPACING_M / 2.0
    far = Thermocouple(
        "far", (center + 4 * SPACING_M, center + 11 * SPACING_M, center + 11 * SPACING_M)
    )
    near = replace(far, name="near", position_m=(center + 7 * SPACING_M, *far.position_m[1:]))
    seen: list[ObservedStep] = []
    values: list[tuple[float, float]] = []

    class Watch:
        name = "watch"

        def start(self, run: ObservedRun) -> None:
            pass

        def observe(self, step: ObservedStep) -> None:
            seen.append(step)
            values.append((step.new.temperature_k[4, 11, 11], step.new.temperature_k[7, 11, 11]))

        def finish(self) -> ObserverReport:
            return ObserverReport()

    result = BLOCK.run(80.0, thermocouples=[far, near], observers=[Watch()])
    long_steps(result)
    curves = [record.temperature_k for record in result.thermocouples]
    complete = np.array([step.is_complete for step in seen])
    assert complete[-1]
    assert 0 < np.count_nonzero(complete) < complete.size
    given = np.array(values)
    np.testing.assert_array_equal(curves[1][1:], given[:, 1])  # the box is known at every step
    np.testing.assert_array_equal(curves[0][1:][complete], given[complete, 0])
    times = result.thermocouples[0].time_s
    known = np.concatenate([[0], np.flatnonzero(complete) + 1])
    np.testing.assert_allclose(
        curves[0], np.interp(times, times[known], curves[0][known]), rtol=1e-14
    )
    assert np.all(np.diff(curves[0]) >= 0.0)


def test_an_observer_sees_the_metal_at_every_step() -> None:
    metal = np.isin(BLOCK.ids, METAL_IDS)
    kept: list[Array] = []

    class Watch:
        name = "watch"

        def start(self, run: ObservedRun) -> None:
            pass

        def observe(self, step: ObservedStep) -> None:
            if kept:
                np.testing.assert_array_equal(step.old.temperature_k[metal], kept[-1])
            kept.append(step.new.temperature_k[metal].copy())
            assert not np.array_equal(step.new.temperature_k[metal], step.old.temperature_k[metal])

        def finish(self) -> ObserverReport:
            return ObserverReport()

    result = BLOCK.run(80.0, observers=[Watch()])
    long_steps(result)
    assert len(kept) == result.time_step.step_count
    np.testing.assert_array_equal(kept[-1], result.outputs[-1].temperature_k[metal])


def test_both_states_see_the_same_mold_beside_the_box_during_a_long_step() -> None:
    """The short steps use two states in turn, and only the first one has the mold of the start."""
    problem = BLOCK.problem()
    plan = plan_long_steps(problem, METAL_IDS)
    assert plan is not None
    step = NumpyUpdateStep(problem)
    long = LongSteps(plan, step.split(plan.box), problem.shape)
    rng = np.random.default_rng(3131)
    first, second = (
        ThermalState(*(rng.uniform(300.0, 1800.0, problem.shape) for _ in range(2)))
        for _ in range(2)
    )
    inside = second.temperature_k[plan.box.slices].copy()
    assert long.begin(first, second, 10**6, 0.0)
    sides = plan.box.sides(problem.shape)
    assert len(sides) == 6
    for side in sides:
        np.testing.assert_array_equal(
            second.temperature_k[side.beyond], first.temperature_k[side.beyond]
        )
    np.testing.assert_array_equal(second.temperature_k[plan.box.slices], inside)


def test_the_heat_of_the_outer_faces_adds_up_to_that_of_the_run(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """One layer of sand between metal and cooled side, so faces of the box and others count."""
    kept: list[Any] = []
    original = solver._box_warnings

    def keep(run: Any, *others: Any) -> Any:
        kept.append(run)
        return original(run, *others)

    monkeypatch.setattr(solver, "_box_warnings", keep)
    side = Convection(500.0, 300.0, "invented")
    case = Case(block((10, 8, 6), 8)[:, 7:], closed(y_min=side))
    result = case.run(settings={"stop_when_solid": True})
    long_steps(result)
    (run,) = kept
    near_j, far_j = (
        math.fsum(float(heat.heat_j_per_m2.sum()) for heat in heats) * SPACING_M**2
        for heats in (run._near_side_heats, run._far_side_heats)
    )
    # Counted as positive where it leaves the mold.
    assert near_j > 0.0
    assert far_j > 0.0
    assert near_j + far_j == pytest.approx(-result.outputs[-1].outer_heat_j, rel=1e-12)


@pytest.mark.parametrize("name", ["side held cold", "open riser"])
def test_the_heat_through_the_sides_of_the_mold_is_that_of_equal_steps(name: str) -> None:
    """A held side draws off heat, here through faces around the box."""
    case = CASES[name]
    if name == "open riser":
        case = replace(
            case,
            outer=closed(
                open_metal=Convection(60.0, 300.0, "invented"),
                y_min=Convection(500.0, 300.0, "invented"),
            ),
        )
    runs = [
        case.run(settings={"stop_when_solid": True, "long_mold_steps": long})
        for long in (False, True)
    ]
    for run in runs:
        assert run.outputs[-1].outer_heat_j < 0.0
    assert runs[1].outputs[-1].outer_heat_j == pytest.approx(
        runs[0].outputs[-1].outer_heat_j, rel=2e-3
    )
    found = [{w.quantity: w.value for w in run.warnings} for run in runs]
    assert found[0].keys() == found[1].keys()
    for quantity, value in found[0].items():
        if value is not None:
            assert found[1][quantity] == pytest.approx(value, rel=5e-3)


def test_the_setting_must_be_a_bool() -> None:
    with pytest.raises(TypeError, match="long_mold_steps must be a bool"):
        RunSettings(end_time_s=1.0, long_mold_steps=1)  # type: ignore[arg-type]
