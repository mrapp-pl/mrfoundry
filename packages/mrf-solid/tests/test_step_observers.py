"""Tests of the look at every step of a solidification run.

The two materials are fictitious, with round values, and must not be copied into data/materials.
"""

from __future__ import annotations

import math
import tracemalloc
from collections.abc import Callable
from pathlib import Path
from typing import Any, cast

import numpy as np
import pytest

from mrfoundry.core.materials import Layer, Material, ResolvedEntry, ResolvedMaterial
from mrfoundry.core.validity import RuleWarning, WarningCode
from mrfoundry.mesh import MaterialCategory, MaterialDomain, MaterialEntry, MaterialTable
from mrfoundry.solid import (
    EvaluationTemperature,
    InstantFill,
    LiquidRegions,
    NativeUpdateStep,
    Niyama,
    NumpyUpdateStep,
    ObservedRun,
    ObservedStep,
    ObserverReport,
    RunSettings,
    SolidificationResult,
    UpdateStepFactory,
    simulate_solidification,
)
from mrfoundry.solid.liquid_regions import label_regions

METAL, SAND, RISER = 1, 2, 3
TABLE = MaterialTable(
    (
        MaterialEntry(METAL, "fictitious_alloy", MaterialCategory.CASTING),
        MaterialEntry(SAND, "fictitious_sand", MaterialCategory.SAND),
        MaterialEntry(RISER, "fictitious_alloy", MaterialCategory.RISER),
    )
)


def entry(prop: str, unit: str, value: float | None = None, **extra: Any) -> dict[str, Any]:
    given: dict[str, Any] = {
        "property": prop,
        "unit": unit,
        "description": "Fictitious.",
        "confidence": "low",
        "origin": "literature",
        "source": {"bibtex_key": "Fixture2000", "page": "1"},
        **extra,
    }
    if value is not None:
        given |= {"value": value, "valid_range": {"min": 0.0, "max": math.inf, "unit": unit}}
    return given


def table(prop: str, unit: str, value: float) -> dict[str, Any]:
    return entry(prop, unit, temperature_k=[200.0, 1300.0], values=[value, value])


def material(name: str, *entries: dict[str, Any], **fields: Any) -> ResolvedMaterial:
    model = Material.model_validate(
        {
            "id": name,
            "description": "Fictitious material for tests, not a real one.",
            "properties": [e for e in entries if "value" in e],
            "tables": [e for e in entries if "values" in e],
            **fields,
        }
    )
    return ResolvedMaterial(
        model, {e.key: ResolvedEntry(e, Layer.PUBLIC, Path(f"{name}.toml")) for e in model.entries}
    )


def materials() -> dict[str, ResolvedMaterial]:
    common = (
        entry("density_solid_kg_per_m3", "kg/m3", 1000.0, at_temperature_k=300.0),
        table("specific_heat_j_per_kg_k", "J/(kg*K)", 100.0),
        table("thermal_conductivity_w_per_m_k", "W/(m*K)", 10.0),
    )
    given = [
        material(
            "fictitious_alloy",
            *common,
            entry("latent_heat_j_per_kg", "J/kg", 20000.0),
            entry("melting_temperature_k", "K", 800.0),
            kind="alloy",
            family="cast_steel",
            thermal_model="cp_latent",
        ),
        material("fictitious_sand", *common, kind="mold"),
        material(
            "fictitious_contact",
            entry("heat_transfer_coefficient_w_per_m2_k", "W/(m2*K)", 1000.0),
            kind="interface",
            alloy_id="fictitious_alloy",
            mold_id="fictitious_sand",
        ),
    ]
    return {m.id: m for m in given}


def run(
    *observers: Any,
    end_time_s: float = 5.0,
    stop_requested: Callable[[], bool] | None = None,
    update_step: UpdateStepFactory = NumpyUpdateStep,
    **settings: Any,
) -> SolidificationResult:
    ids = np.full((7, 6, 5), SAND, dtype=np.uint8)
    ids[2:5, 2:4, 2:3] = METAL
    return simulate_solidification(
        MaterialDomain(ids, (0.0, 0.0, 0.0), (0.01, 0.01, 0.01), TABLE),
        materials(),
        initial=InstantFill(1000.0, 300.0),
        settings=RunSettings(end_time_s=end_time_s, **settings),
        observers=observers,
        stop_requested=stop_requested,
        update_step=update_step,
    )


class Recorder:
    """Keeps copies of what it sees."""

    def __init__(self, name: str = "recorder", warnings: tuple[RuleWarning, ...] = ()) -> None:
        self.name = name
        self.warnings = warnings
        self.calls: list[str] = []

    def start(self, run: ObservedRun) -> None:
        self.calls = ["start"]
        self.run = run
        self.spans: list[tuple[float, float, float]] = []
        self.temperatures: list[tuple[Any, Any]] = []

    def observe(self, step: ObservedStep) -> None:
        self.calls.append("observe")
        self.spans.append((step.start_s, step.length_s, step.end_s))
        self.temperatures.append((step.old.temperature_k.copy(), step.new.temperature_k.copy()))

    def finish(self) -> ObserverReport:
        self.calls.append("finish")
        return ObserverReport(self.warnings, {"setting": 3})


def test_an_observer_sees_every_step_once_and_in_order() -> None:
    seen = Recorder()
    result = run(seen)
    steps = result.time_step.step_count
    assert steps > 5
    assert seen.calls == ["start", *["observe"] * steps, "finish"]
    assert seen.spans[0][0] == 0.0
    assert seen.spans[-1][2] == result.end_time_s
    for (_, _, end_s), (start_s, _, _) in zip(seen.spans, seen.spans[1:], strict=False):
        assert start_s == end_s
    # One step ends where the next begins; the first starts from the filled mold and the last
    # ends at the state of the result.
    for (_, new), (old, _) in zip(seen.temperatures, seen.temperatures[1:], strict=False):
        np.testing.assert_array_equal(old, new)
    first = seen.temperatures[0][0]
    np.testing.assert_array_equal(np.unique(first), [300.0, 1000.0])
    np.testing.assert_array_equal(seen.temperatures[-1][1], result.outputs[-1].temperature_k)


def test_an_observer_gets_the_metal_and_its_material() -> None:
    seen = Recorder()
    result = run(seen)
    ids = result.domain.material_ids
    np.testing.assert_array_equal(seen.run.metal_cells, np.flatnonzero(ids == METAL))
    assert seen.run.alloy.id == seen.run.metal_table.material_id == "fictitious_alloy"
    assert seen.run.domain is result.domain


def test_observers_do_not_change_the_run() -> None:
    with_observers, without = run(Recorder("a"), Recorder("b")), run()
    np.testing.assert_array_equal(
        with_observers.outputs[-1].temperature_k, without.outputs[-1].temperature_k
    )
    np.testing.assert_array_equal(
        with_observers.solidification_time_s, without.solidification_time_s
    )
    assert with_observers.warnings == without.warnings


def test_the_report_of_an_observer_reaches_the_result() -> None:
    warning = RuleWarning(code=WarningCode.LOW_CONFIDENCE, quantity="fictitious", message="Test.")
    result = run(Recorder("a", (warning,)), Recorder("b", (warning,)))
    assert result.warnings.count(warning) == 1
    assert result.provenance["observers"] == {"a": {"setting": 3}, "b": {"setting": 3}}
    assert any(w["quantity"] == "fictitious" for w in result.provenance["warnings"])
    assert run().provenance["observers"] == {}


@pytest.mark.parametrize("end_time_s", [1.0, 1e4])
def test_a_run_finishes_its_observers_however_it_ends(end_time_s: float) -> None:
    # Cut off with liquid metal left, or stopped when all metal is solid.
    seen = Recorder()
    result = run(seen, stop_when_solid=True, end_time_s=end_time_s)
    assert (result.end_time_s == 1.0) == bool(np.isnan(result.solidification_time_s[3, 2, 2]))
    assert seen.calls.count("finish") == 1


@pytest.mark.parametrize("where", ["start", "observe", "finish"])
def test_an_error_of_an_observer_ends_the_run_with_that_error(where: str) -> None:
    class Failing(Recorder):
        pass

    def fail(*_: Any) -> None:
        raise RuntimeError("from the observer")

    failing, other = Failing(), Recorder("other")
    setattr(failing, where, fail)
    with pytest.raises(RuntimeError, match="from the observer"):
        run(failing, other)
    assert "finish" not in other.calls


def test_an_observer_cannot_write_into_the_states() -> None:
    class Writer(Recorder):
        def observe(self, step: ObservedStep) -> None:
            for state in (step.old, step.new):
                for values in (state.enthalpy_j_per_m3, state.temperature_k):
                    with pytest.raises(ValueError, match="read-only"):
                        values[0, 0, 0] = 1.0
            super().observe(step)

    writer = Writer()
    run(writer)
    assert writer.calls.count("observe") > 5
    with pytest.raises(ValueError, match="read-only"):
        writer.run.metal_cells[0] = 1


def test_every_observer_needs_its_own_name() -> None:
    with pytest.raises(ValueError, match="every observer needs its own name"):
        run(Recorder("a"), Recorder("a"))


def test_an_observer_can_serve_one_run_after_the_other() -> None:
    seen = Recorder()
    first = run(seen).time_step.step_count
    second = run(seen, end_time_s=1.0).time_step.step_count
    assert second < first
    assert seen.calls.count("observe") == second


def test_the_steps_have_their_true_length_also_the_last_one() -> None:
    class Lengths(Recorder):
        def observe(self, step: ObservedStep) -> None:
            super().observe(step)
            assert step.end_s - step.start_s == pytest.approx(step.length_s, rel=1e-9)
            lengths.append(step.length_s)

    lengths: list[float] = []
    step_s = run().time_step.time_step_s
    result = run(Lengths("a"), end_time_s=3.4 * step_s)
    assert lengths == pytest.approx([step_s, step_s, step_s, 0.4 * step_s])
    assert result.end_time_s == pytest.approx(3.4 * step_s)


def test_observers_may_come_from_a_generator() -> None:
    seen = Recorder("a")
    ids = np.full((3, 3, 3), SAND, dtype=np.uint8)
    ids[1, 1, 1] = METAL
    given: Any = (observer for observer in [seen])
    result = simulate_solidification(
        MaterialDomain(ids, (0.0, 0.0, 0.0), (0.01, 0.01, 0.01), TABLE),
        materials(),
        initial=InstantFill(1000.0, 300.0),
        settings=RunSettings(end_time_s=1.0),
        observers=given,
    )
    assert "a" in result.provenance["observers"]


def test_a_name_that_changes_during_the_run_loses_no_report() -> None:
    class Renamed(Recorder):
        def finish(self) -> ObserverReport:
            report = super().finish()
            self.name = "b"
            return report

    result = run(Renamed("a"), Recorder("b"))
    assert list(result.provenance["observers"]) == ["a", "b"]


# --- stopping ------------------------------------------------------------------------------


def _after(steps: int) -> Callable[[], bool]:
    """Asks to stop after that many steps."""
    asked: list[None] = []

    def stop_requested() -> bool:
        asked.append(None)
        return len(asked) == steps

    return stop_requested


def test_a_stopped_run_is_the_run_up_to_that_step() -> None:
    stopped = run(stop_requested=_after(3), time_step_s=0.1, output_times_s=(0.1, 4.0))
    whole = run(end_time_s=0.3, time_step_s=0.1, output_times_s=(0.1,))
    assert stopped.time_step.step_count == 3
    assert stopped.end_time_s == pytest.approx(0.3)
    assert [state.time_s for state in stopped.outputs] == pytest.approx([0.1, 0.3])
    for one, other in zip(stopped.outputs, whole.outputs, strict=True):
        np.testing.assert_allclose(one.temperature_k, other.temperature_k, rtol=1e-12)
    np.testing.assert_allclose(stopped.solidification_time_s, whole.solidification_time_s)

    assert stopped.stopped_by_caller
    assert stopped.provenance["stopped_by_caller"] is True
    [warning] = [w for w in stopped.warnings if w.quantity == "stopped_at_s"]
    assert warning.value == stopped.end_time_s
    assert "the caller stopped the run at 0.3 s" in warning.message
    assert "metal_not_solid_volume_m3" in {w.quantity for w in stopped.warnings}
    assert not whole.stopped_by_caller
    assert whole.provenance["stopped_by_caller"] is False


@pytest.mark.parametrize("answer", ["no", 1, None])
def test_a_stop_request_must_return_a_bool(answer: Any) -> None:
    with pytest.raises(TypeError, match="must return a bool"):
        run(stop_requested=lambda: answer)


def test_a_stop_request_must_be_a_function() -> None:
    not_a_function: Any = True
    with pytest.raises(TypeError, match="must be a function"):
        run(stop_requested=not_a_function)
    numpy_true: Any = np.True_
    assert run(stop_requested=lambda: numpy_true).stopped_by_caller


def test_the_observers_of_a_stopped_run_finish() -> None:
    class Counter:
        name = "counter"
        steps = 0
        finished = 0

        def start(self, run: ObservedRun) -> None: ...

        def observe(self, step: ObservedStep) -> None:
            self.steps += 1

        def finish(self) -> ObserverReport:
            self.finished += 1
            return ObserverReport(provenance={"steps": self.steps})

    counter = Counter()
    result = run(counter, stop_requested=_after(2))
    assert (counter.steps, counter.finished) == (2, 1)
    assert result.provenance["observers"] == {"counter": {"steps": 2}}


def test_a_run_that_ends_by_itself_was_not_stopped() -> None:
    whole = run(end_time_s=0.3, time_step_s=0.1)
    # The end time is reached in the step after which the caller would ask to stop.
    late = run(end_time_s=0.3, time_step_s=0.1, stop_requested=_after(whole.time_step.step_count))
    assert not late.stopped_by_caller
    solid = run(end_time_s=1000.0, stop_when_solid=True)
    assert solid.end_time_s < 1000.0
    same = run(
        end_time_s=1000.0,
        stop_when_solid=True,
        stop_requested=_after(solid.time_step.step_count),
    )
    assert same.end_time_s == solid.end_time_s
    assert not same.stopped_by_caller
    assert not solid.stopped_by_caller


@pytest.mark.parametrize("step", [NumpyUpdateStep, NativeUpdateStep])
@pytest.mark.parametrize("steps", [3, 100])
def test_the_last_state_stays_until_the_observer_finishes(
    step: UpdateStepFactory, steps: int
) -> None:
    class Keeper(Recorder):
        def observe(self, step: ObservedStep) -> None:
            super().observe(step)
            self.state = step.new
            self.copies = (step.new.enthalpy_j_per_m3.copy(), step.new.temperature_k.copy())

        def finish(self) -> ObserverReport:
            np.testing.assert_array_equal(self.state.enthalpy_j_per_m3, self.copies[0])
            np.testing.assert_array_equal(self.state.temperature_k, self.copies[1])
            return super().finish()

    run(
        Keeper(),
        stop_requested=_after(steps),
        update_step=step,
        end_time_s=1.0,
        time_step_s=0.1,
        output_times_s=(0.25, 0.3, 0.95, 1.0),
    )


def test_an_unfinished_run_says_that_its_times_may_not_be_the_last() -> None:
    result = run(end_time_s=0.3, time_step_s=0.1)
    [warning] = [w for w in result.warnings if w.quantity == "metal_not_solid_volume_m3"]
    assert "can melt again" in warning.message


# -- memory ------------------------------------------------------------


def niyama() -> Niyama:
    return Niyama(EvaluationTemperature(790.0, source="fictitious"))


def l_with_riser(scale: int) -> MaterialDomain:
    """An L of 6 x 1 x 1 and 1 x 4 x 1 blocks with a riser of one block on its corner, in sand."""
    blocks = np.full((9, 8, 5), SAND, dtype=np.uint8)
    blocks[1:7, 1, 1] = METAL
    blocks[1, 1:5, 1] = METAL
    blocks[1, 1, 2] = RISER
    ids = blocks.repeat(scale, 0).repeat(scale, 1).repeat(scale, 2)
    return MaterialDomain(ids, (0.0, 0.0, 0.0), (0.002, 0.002, 0.002), TABLE)


def test_the_memory_of_the_observers_worked_out_by_hand() -> None:
    domain = l_with_riser(1)
    # 9 * 8 * 5 = 360 cells; 6 + 3 + 1 = 10 of them metal, in a box of 6 x 4 x 2 = 48 cells.
    assert niyama().memory_bytes(domain) == 37 * 360 + 56 * 10
    assert LiquidRegions().memory_bytes(domain) == 360 + 25 * 48


def test_a_domain_without_metal_has_a_memory_too() -> None:
    sand = MaterialDomain(np.full((2, 3, 4), SAND, np.uint8), (0.0,) * 3, (0.01,) * 3, TABLE)
    assert niyama().memory_bytes(sand) == 37 * 24
    assert LiquidRegions().memory_bytes(sand) == 24


class Meter:
    """Measures the most memory that an observer holds at one time."""

    def __init__(self, observer: Any) -> None:
        self._observer = observer
        self.name: str = observer.name
        self._held = 0
        self.peak = 0

    def _call(self, call: Callable[..., Any], *given: Any) -> Any:
        before = tracemalloc.get_traced_memory()[0]
        tracemalloc.reset_peak()
        returned = call(*given)
        after, peak = tracemalloc.get_traced_memory()
        self.peak = max(self.peak, self._held + peak - before)
        self._held += after - before
        return returned

    def start(self, run: ObservedRun) -> None:
        self._call(self._observer.start, run)

    def observe(self, step: ObservedStep) -> None:
        self._call(self._observer.observe, step)

    def finish(self) -> ObserverReport:
        return cast(ObserverReport, self._call(self._observer.finish))


@pytest.mark.parametrize("sand_only_around", [True, False])
def test_the_observers_hold_the_memory_that_they_say(sand_only_around: bool) -> None:
    if sand_only_around:
        ids = np.full((44, 44, 44), SAND, dtype=np.uint8)
        ids[2:42, 2:42, 2:42] = METAL
        ids[2:42, 2:42, 30:42] = RISER
        domain = MaterialDomain(ids, (0.0, 0.0, 0.0), (0.002, 0.002, 0.002), TABLE)
    else:
        domain = l_with_riser(8)
    label_regions(np.ones((1, 1, 1), dtype=np.bool_), 6)  # imports SciPy, which is not counted
    meters = [Meter(niyama()), Meter(LiquidRegions())]
    tracemalloc.start()
    try:
        result = simulate_solidification(
            domain,
            materials(),
            initial=InstantFill(1000.0, 300.0),
            settings=RunSettings(end_time_s=0.5),  # some of the metal is solid by then
            observers=meters,
            update_step=NativeUpdateStep,
        )
    finally:
        tracemalloc.stop()
    solid = np.isfinite(result.solidification_time_s)
    assert 0 < np.count_nonzero(solid) < np.count_nonzero(domain.material_ids != SAND)
    shares = [
        meters[0].peak / niyama().memory_bytes(domain),
        meters[1].peak / LiquidRegions().memory_bytes(domain),
    ]
    assert 0.95 <= shares[0] <= 1.02
    assert 0.75 <= shares[1] <= 1.02
