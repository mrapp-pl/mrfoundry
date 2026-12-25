"""Speed, memory and smaller numbers of the C++ step: part (e) of the solver speed study.

Usage::

    uv run python tools/solid_speed/native_core.py speed [--voxel-mm 2] [--threads 1 4]
    uv run python tools/solid_speed/native_core.py memory [--voxel-mm 2]
    uv run python tools/solid_speed/native_core.py float32 [--voxel-mm 4] [--case plain]

* ``speed`` times single steps of the installed ``mrf-native`` from a state in the middle of a run.
  Run it in two worktrees to compare two versions of the core.
* ``memory`` gives the peak memory of the NumPy arrays in each phase of a run, per cell.
* ``float32`` runs a case with a state that is rounded to ``float32`` after every step, while the
  arithmetic stays in ``float64``. That is the best a smaller state can do. Two states are tried:

  - *T*: only the temperature is rounded. The heat through a face is still one number that one
    cell gets and the other gives, so the balance stays closed to rounding. The step only sees
    temperatures that are wrong by up to half the spacing of ``float32`` (1.5e-5 K at 300 K).
  - *H and T*: the enthalpy is rounded as well. What the two cells of a face store is no longer
    what went through it. A change below half the spacing at H is lost, in every step again, so a
    slow cell stands still however long the run is.

All materials are fictitious (``cases.py``).
"""

from __future__ import annotations

import argparse
import statistics
import sys
import time
import tracemalloc
from pathlib import Path
from typing import Any

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))

from cases import (  # type: ignore[import-not-found]
    FILL,
    Case,
    make_domain,
    make_materials,
    make_outer,
    variants,
)
from outcome import compare, run_case  # type: ignore[import-not-found]

from mrfoundry.solid import (
    ConductionProblem,
    NativeUpdateStep,
    RunSettings,
    ThermalState,
    simulate_solidification,
)
from mrfoundry.solid.conduction import step_limit
from mrfoundry.solid.run_setup import set_up_run

WARM_UP_STEPS = 300


def speed(case: Case, threads: list[int], steps: int) -> None:
    """Print the time of a step per cell, as the median and the fastest of ``steps``."""
    problem = set_up_run(make_domain(case), make_materials(case), FILL, make_outer(case)).problem
    metal_k, sand_k = FILL.pour_temperature_k, FILL.mold_temperature_k
    temperature = problem.per_cell(lambda number, _: metal_k if number <= 2 else sand_k)
    flat = temperature.reshape(-1)
    enthalpy = problem.per_cell(
        lambda number, cells: problem.enthalpy_tables[number].enthalpy_j_per_m3(flat[cells])
    )
    old = ThermalState(enthalpy, temperature)
    new = ThermalState(np.ones(problem.shape), np.ones(problem.shape))
    time_step_s = 0.5 * step_limit(problem).time_step_s
    cores = {count: NativeUpdateStep(problem, threads=count) for count in threads}
    for _ in range(WARM_UP_STEPS):
        cores[threads[-1]].advance(old, new, time_step_s)
        old, new = new, old
    print(f"{case.name}, {problem.shape} = {flat.size} cells\n")
    print("| Threads | median, ns/cell | fastest, ns/cell |\n|---:|---:|---:|")
    for count, core in cores.items():
        times_s = []
        for _ in range(steps):
            start = time.perf_counter()
            core.advance(old, new, time_step_s)
            times_s.append(time.perf_counter() - start)
        to_ns = 1e9 / flat.size
        print(
            f"| {count} | {statistics.median(times_s) * to_ns:.2f} | {min(times_s) * to_ns:.2f} |"
        )


def memory(case: Case) -> None:
    """Print the peak of the NumPy arrays in the phases of a short run, per cell of the grid."""
    peaks: dict[str, int] = {}

    class Marking(NativeUpdateStep):
        def __init__(self, problem: ConductionProblem) -> None:
            super().__init__(problem)
            self._steps = 0
            peaks["set-up with the step limit"] = tracemalloc.get_traced_memory()[1]
            tracemalloc.reset_peak()

        def advance(self, old: ThermalState, new: ThermalState, time_step_s: float) -> float:
            self._steps += 1
            peaks["steps"] = tracemalloc.get_traced_memory()[1]
            if self._steps == 5:
                tracemalloc.reset_peak()
            return super().advance(old, new, time_step_s)

    materials = make_materials(case)
    problem = set_up_run(make_domain(case), materials, FILL, make_outer(case)).problem
    settings = RunSettings(4.5 * 0.5 * step_limit(problem).time_step_s)
    del problem
    tracemalloc.start()
    domain = make_domain(case)
    tracemalloc.reset_peak()
    result = simulate_solidification(
        domain, materials, initial=FILL, settings=settings, outer=make_outer(case),
        update_step=Marking,
    )  # fmt: skip
    peaks["end, with the result"] = tracemalloc.get_traced_memory()[1]
    del result
    tracemalloc.stop()
    print("| Phase | peak, bytes per cell |\n|---|---:|")
    for phase, peak in peaks.items():
        print(f"| {phase} | {peak / domain.cell_count:.1f} |")


class Rounded(NativeUpdateStep):
    """The step with a state that is rounded to ``float32`` after it."""

    round_enthalpy = False

    def __init__(self, problem: ConductionProblem) -> None:
        super().__init__(problem)
        self._inside = problem.material_ids != 0
        self.steps = 0
        self.lost_changes = 0
        self.changes = 0

    def advance(self, old: ThermalState, new: ThermalState, time_step_s: float) -> float:
        heat_j = super().advance(old, new, time_step_s)
        self.steps += 1
        new.temperature_k[...] = new.temperature_k.astype(np.float32)
        if self.round_enthalpy:
            moved = (new.enthalpy_j_per_m3 != old.enthalpy_j_per_m3) & self._inside
            new.enthalpy_j_per_m3[...] = new.enthalpy_j_per_m3.astype(np.float32)
            self.changes += int(np.count_nonzero(moved))
            stands = moved & (new.enthalpy_j_per_m3 == old.enthalpy_j_per_m3)
            self.lost_changes += int(np.count_nonzero(stands))
        return heat_j


class RoundedBoth(Rounded):
    """The same with the enthalpy rounded too."""

    round_enthalpy = True


def float32(case: Case) -> None:
    """Print what the rounded states change in a run."""
    reference = run_case(case, observe=False)
    print(f"{case.name}, {reference.extra['cells']} cells, {reference.steps} steps\n")
    print(
        "| State | last solidification time | per cell, p99 | max | largest curve error, K | "
        "heat balance | changes lost |\n|---|---:|---:|---:|---:|---:|---:|"
    )
    for name, kind in (("T", Rounded), ("H and T", RoundedBoth)):
        made: list[Any] = []

        def factory(problem: ConductionProblem, kind: Any = kind, made: Any = made) -> Any:
            made.append(kind(problem))
            return made[-1]

        ours = run_case(case, factory, observe=False)
        found = compare(ours, reference)
        lost = made[0].lost_changes / max(made[0].changes, 1)
        print(
            f"| {name} | {found['last_solid_error']:+.1e} | {found['solid_time']['p99_abs']:.1e} | "
            f"{found['solid_time']['max_abs']:.1e} | {max(found['curves_max_k'].values()):.1e} | "
            f"{ours.heat_error:.1e} | {lost:.1%} |"
        )


def main() -> int:
    """Run one part."""
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    parser.add_argument("part", choices=("speed", "memory", "float32"))
    parser.add_argument("--voxel-mm", type=float, default=2.0)
    parser.add_argument("--case", default="plain")
    parser.add_argument("--threads", type=int, nargs="+", default=[1, 4])
    parser.add_argument("--steps", type=int, default=20)
    args = parser.parse_args()
    case = next(c for c in variants(args.voxel_mm / 1000.0) if c.name == args.case)
    if args.part == "speed":
        speed(case, args.threads, args.steps)
    elif args.part == "memory":
        memory(case)
    else:
        float32(case)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
