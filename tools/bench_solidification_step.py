"""Benchmark the time step of mrf-solid: the NumPy step against the native one.

Usage::

    uv run python tools/bench_solidification_step.py [--cells 1e6] [--steps 10]
        [--cores numpy native] [--threads 1 2 4] [--metal-share 0.2] [--measure step run]
        [--json out.json]

Every case is a block of metal on a chill, in a cubic box of sand with heat transfer on all its
sides. The block takes ``--metal-share`` of the box. The materials are fictitious: their values
only make every branch of the step do its work.

* ``step`` takes single steps (:class:`~mrfoundry.solid.UpdateStep`) from a smooth temperature
  field in which a part of the metal is freezing. Its memory is what making the step and
  taking it adds to the problem and the two states.
* ``run`` calls :func:`mrfoundry.solid.simulate_solidification` for ``--steps`` steps. "Between
  steps" is the time from the end of a step to the start of the next one: the liquidus and
  solidification times and the other records. Its memory counts from before the grid was made,
  once for the set-up and once for the steps with the result.

Times are medians over the steps. The NumPy step runs on one thread only, so ``--threads`` applies
to the native one.

Each case runs in a process of its own (``spawn``). Its memory is the peak of the resident memory
(``VmHWM`` in ``/proc/self/status``), because ``tracemalloc`` does not see the memory of C++. The
peak is reset where a phase begins, which only Linux can do; elsewhere the memory is "n/a".

The numbers in this file are benchmark settings, not material data (AGENTS.md rule 2). Exit codes:
0 when the run finished, 2 for bad arguments.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import contextlib
import ctypes
import json
import math
import multiprocessing
import statistics
import sys
import time
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))

from bench_hot_spots import parse_proc_status  # type: ignore[import-not-found]
from mrfoundry.core.materials import Layer, Material, ResolvedEntry, ResolvedMaterial
from mrfoundry.mesh import MaterialCategory, MaterialDomain, MaterialEntry, MaterialTable
from mrfoundry.solid import (
    ConductionProblem,
    Convection,
    InstantFill,
    NativeUpdateStep,
    NumpyUpdateStep,
    OuterConditions,
    RunSettings,
    Side,
    ThermalState,
    UpdateStep,
    simulate_solidification,
)
from mrfoundry.solid.conduction import step_limit
from mrfoundry.solid.run_setup import set_up_run

CORES = ("numpy", "native")
MEASURES = ("step", "run")

METAL, SAND, CHILL = 1, 2, 3
ALLOY_ID, SAND_ID, CHILL_ID = "fictitious_alloy", "fictitious_sand", "fictitious_chill"
TABLE = MaterialTable(
    (
        MaterialEntry(METAL, ALLOY_ID, MaterialCategory.CASTING),
        MaterialEntry(SAND, SAND_ID, MaterialCategory.SAND),
        MaterialEntry(CHILL, CHILL_ID, MaterialCategory.CHILL),
    )
)
CHILL_LAYERS = 2
SPACING_M = (0.004, 0.005, 0.006)
POUR_K, MOLD_K, ENVIRONMENT_K = 900.0, 300.0, 290.0
FILL = InstantFill(pour_temperature_k=POUR_K, mold_temperature_k=MOLD_K)
OUTER = OuterConditions(
    {
        side: Convection(50.0, ENVIRONMENT_K, "fictitious")
        for side in Side
        if side is not Side.OUTSIDE
    }
)
SAFETY_FACTOR = 0.5
SMALL_CELLS = 1000
MAX_THREADS = 1024  # of the native step

UNITS = {
    "density_solid_kg_per_m3": "kg/m3",
    "latent_heat_j_per_kg": "J/kg",
    "solid_fraction": "1",
    "specific_heat_j_per_kg_k": "J/(kg*K)",
    "thermal_conductivity_w_per_m_k": "W/(m*K)",
    "heat_transfer_coefficient_w_per_m2_k": "W/(m2*K)",
}


@dataclass(frozen=True)
class Case:
    """One benchmark case."""

    measure: str
    core: str
    threads: int
    cells: int
    steps: int
    metal_share: float


def _material(name: str, values: dict[str, float | dict[float, float]], **fields: Any) -> Any:
    """A fictitious material; a value over temperature is given as ``{temperature_k: value}``."""
    entries: list[dict[str, Any]] = []
    for prop, value in values.items():
        unit = UNITS[prop]
        entry: dict[str, Any] = {
            "property": prop,
            "unit": unit,
            "description": "Fictitious value of a benchmark.",
            "confidence": "low",
            "origin": "literature",
            "source": {"bibtex_key": "Fictitious2000", "page": "1"},
        }
        if isinstance(value, dict):
            entry |= {"temperature_k": list(value), "values": list(value.values())}
        else:
            entry |= {"value": value, "valid_range": {"min": 0.0, "max": math.inf, "unit": unit}}
        if prop == "density_solid_kg_per_m3":
            entry["at_temperature_k"] = MOLD_K
        if prop == "solid_fraction":
            entry["basis"] = "mass"
        entries.append(entry)
    model = Material.model_validate(
        {
            "id": name,
            "description": "Fictitious material of a benchmark, not a real one.",
            "properties": [entry for entry in entries if "value" in entry],
            "tables": [entry for entry in entries if "values" in entry],
            **fields,
        }
    )
    return ResolvedMaterial(
        model,
        {entry.key: ResolvedEntry(entry, Layer.PUBLIC, Path("none")) for entry in model.entries},
    )


def make_materials() -> dict[str, ResolvedMaterial]:
    """The alloy, the two mold materials and their interfaces, all fictitious."""
    heat: dict[float, float] = {200.0: 80.0, 400.0: 95.0, 600.0: 130.0, 800.0: 120.0, 1300.0: 90.0}
    freezing = {200.0: 1.0, 750.0: 1.0, 800.0: 0.4, 850.0: 0.0, 1300.0: 0.0}
    conductivity = {200.0: 30.0, 500.0: 20.0, 700.0: 8.0, 900.0: 11.0, 1300.0: 20.0}

    def mold(name: str, conductivity: dict[float, float]) -> Any:
        return _material(
            name,
            {
                "density_solid_kg_per_m3": 1000.0,
                "specific_heat_j_per_kg_k": heat,
                "thermal_conductivity_w_per_m_k": conductivity,
            },
            kind="mold",
        )

    def interface(name: str, mold_id: str, coefficient: float) -> Any:
        return _material(
            name,
            {"heat_transfer_coefficient_w_per_m2_k": coefficient},
            kind="interface",
            alloy_id=ALLOY_ID,
            mold_id=mold_id,
        )

    materials = [
        _material(
            ALLOY_ID,
            {
                "density_solid_kg_per_m3": 1000.0,
                "latent_heat_j_per_kg": 5e4,
                "solid_fraction": freezing,
                "specific_heat_j_per_kg_k": heat,
                "thermal_conductivity_w_per_m_k": conductivity,
            },
            kind="alloy",
            family="cast_steel",
            thermal_model="cp_latent",
        ),
        mold(SAND_ID, {200.0: 1.0, 500.0: 2.0, 1300.0: 3.0}),
        mold(CHILL_ID, {200.0: 60.0, 1300.0: 50.0}),
        interface("fictitious_sand_contact", SAND_ID, 800.0),
        interface("fictitious_chill_contact", CHILL_ID, 5000.0),
    ]
    return {material.id: material for material in materials}


def make_domain(cells: int, metal_share: float) -> MaterialDomain:
    """A cubic box of about ``cells`` cells with a block of metal on a chill in its middle."""
    edge = max(8, round(cells ** (1.0 / 3.0)))
    block = min(max(1, round(edge * metal_share ** (1.0 / 3.0))), edge - 2 * (CHILL_LAYERS + 1))
    first = (edge - block) // 2
    across = slice(first, first + block)
    ids = np.full((edge, edge, edge), SAND, dtype=np.uint8)
    ids[across, across, across] = METAL
    ids[across, across, first - CHILL_LAYERS : first] = CHILL
    return MaterialDomain(ids, (0.0, 0.0, 0.0), SPACING_M, TABLE)


def time_step_s() -> float:
    """Length of the steps of every case.

    The step limit depends on the cells next to each other and not on the size of the grid, so a
    small grid gives it without the time and memory a large one needs.
    """
    problem = set_up_run(make_domain(SMALL_CELLS, 0.2), make_materials(), FILL, OUTER).problem
    return SAFETY_FACTOR * step_limit(problem).time_step_s


def make_step(case: Case, problem: ConductionProblem) -> UpdateStep:
    """The step that ``case`` asks for."""
    if case.core == "numpy":
        return NumpyUpdateStep(problem)
    return NativeUpdateStep(problem, threads=case.threads)


def smooth_state(problem: ConductionProblem) -> ThermalState:
    """The pouring temperature in the middle and the mold temperature at the corners."""
    waves = [np.sin(np.pi * (np.arange(n) + 0.5) / n) for n in problem.shape]
    temperature = waves[0][:, None, None] * waves[1][:, None] * waves[2]
    temperature *= POUR_K - MOLD_K
    temperature += MOLD_K
    flat = temperature.reshape(-1)
    enthalpy = problem.per_cell(
        lambda number, cells: problem.enthalpy_tables[number].enthalpy_j_per_m3(flat[cells])
    )
    return ThermalState(enthalpy, temperature)


class PeakMemory:
    """Growth of the resident memory of this process since the last call of :meth:`start`."""

    def __init__(self) -> None:
        self._before: int | None = None

    def start(self) -> None:
        """Begin a phase: forget the peak so far."""
        with contextlib.suppress(AttributeError, OSError, TypeError):  # only glibc has it
            # Free memory that the C library keeps would hide what is allocated next.
            ctypes.CDLL(None).malloc_trim(0)
        try:
            # proc_pid_clear_refs(5): 5 resets the peak to the current resident memory.
            Path("/proc/self/clear_refs").write_text("5", encoding="ascii")
        except OSError:
            self._before = None
        else:
            self._before = self._read("VmRSS")

    def restart_peak(self) -> None:
        """Forget the peak, but keep counting from the same start."""
        before = self._before
        self.start()
        self._before = before

    def growth_bytes(self) -> int | None:
        """The peak minus the memory at the start; ``None`` where it cannot be measured."""
        return None if self._before is None else self._read("VmHWM") - self._before

    @staticmethod
    def _read(key: str) -> int:
        """``VmRSS`` or ``VmHWM`` in bytes."""
        status = Path("/proc/self/status").read_text(encoding="ascii")
        return int(parse_proc_status(status)[key])


def measure_step(case: Case) -> dict[str, Any]:
    """Time and memory of single steps."""
    domain = make_domain(case.cells, case.metal_share)
    problem = set_up_run(domain, make_materials(), FILL, OUTER).problem
    old = smooth_state(problem)
    # Filled, because memory that nothing has written to does not count as resident.
    new = ThermalState(np.ones(problem.shape), np.ones(problem.shape))
    length_s = time_step_s()
    memory = PeakMemory()
    memory.start()
    step = make_step(case, problem)
    durations = []
    for _ in range(case.steps):
        start = time.perf_counter()
        step.advance(old, new, length_s)
        durations.append(time.perf_counter() - start)
        old, new = new, old
    return {
        "cells": domain.material_ids.size,
        "step_s": statistics.median(durations),
        "fastest_step_s": min(durations),
        "step_memory_bytes": memory.growth_bytes(),
    }


def measure_run(case: Case) -> dict[str, Any]:
    """Time and memory of a whole simulation of ``case.steps`` steps."""
    materials, length_s = make_materials(), time_step_s()
    memory = PeakMemory()
    memory.start()
    set_up_bytes: list[int | None] = []
    starts: list[float] = []
    ends: list[float] = []

    def timed_step(problem: ConductionProblem) -> UpdateStep:
        step = make_step(case, problem)
        advance = step.advance

        def timed(old: ThermalState, new: ThermalState, time_step_s: float) -> float:
            if not starts:
                set_up_bytes.append(memory.growth_bytes())
                memory.restart_peak()
            starts.append(time.perf_counter())
            heat_j = advance(old, new, time_step_s)
            ends.append(time.perf_counter())
            return heat_j

        # On the object, so that everything else the step offers stays visible to the run.
        vars(step)["advance"] = timed
        return step

    domain = make_domain(case.cells, case.metal_share)
    # Half a step less, so that rounding cannot add a step.
    end_time_s = (case.steps - 0.5) * length_s
    result = simulate_solidification(
        domain,
        materials,
        initial=FILL,
        outer=OUTER,
        settings=RunSettings(end_time_s=end_time_s, time_step_s=length_s),
        update_step=timed_step,
    )
    assert result.time_step.step_count == case.steps
    steps = [end - start for start, end in zip(starts, ends, strict=True)]
    between = [start - end for start, end in zip(starts[1:], ends, strict=False)]
    return {
        "cells": domain.material_ids.size,
        "step_s": statistics.median(steps),
        "fastest_step_s": min(steps),
        "between_steps_s": statistics.median(between),
        "set_up_memory_bytes": set_up_bytes[0],
        "steps_memory_bytes": memory.growth_bytes(),
    }


def run_case(case: Case) -> dict[str, Any]:
    """Run one case in this process."""
    measured = measure_step(case) if case.measure == "step" else measure_run(case)
    return {**asdict(case), **measured}


def run_isolated(case: Case) -> dict[str, Any]:
    """Run one case in a fresh process, so that its peak memory is its own."""
    context = multiprocessing.get_context("spawn")
    with concurrent.futures.ProcessPoolExecutor(max_workers=1, mp_context=context) as pool:
        return pool.submit(run_case, case).result()


def make_cases(args: argparse.Namespace) -> list[Case]:
    """All cases of the arguments; the NumPy step has one thread count only."""
    return [
        Case(measure, core, threads, cells, args.steps, args.metal_share)
        for measure in args.measure
        for cells in args.cells
        for core in args.cores
        for threads in (args.threads if core == "native" else [1])
    ]


COLUMNS = {
    "step": {
        "Step (ns/cell)": ("step_s", 1e9),
        "Fastest (ns/cell)": ("fastest_step_s", 1e9),
        "Memory of the step (B/cell)": ("step_memory_bytes", 1.0),
    },
    "run": {
        "Step (ns/cell)": ("step_s", 1e9),
        "Between steps (ns/cell)": ("between_steps_s", 1e9),
        "Memory, set-up (B/cell)": ("set_up_memory_bytes", 1.0),
        "Memory, steps (B/cell)": ("steps_memory_bytes", 1.0),
    },
}


def results_table(measure: str, rows: Sequence[dict[str, Any]]) -> str:
    """The results of one kind of measurement as a Markdown table, per cell of the grid."""
    columns = COLUMNS[measure]
    lines = [
        f"| {' | '.join(['Cells', 'Core', 'Threads', *columns])} |",
        "|---" * (3 + len(columns)) + "|",
    ]
    for row in rows:
        if row["measure"] != measure:
            continue
        values = [
            "n/a" if row[key] is None else f"{scale * row[key] / row['cells']:.1f}"
            for key, scale in columns.values()
        ]
        cells = [f"{row['cells']:.2e}", row["core"], str(row["threads"]), *values]
        lines.append(f"| {' | '.join(cells)} |")
    return "\n".join(lines)


def _count(text: str) -> int:
    """A positive whole number; ``1e6`` is accepted too."""
    try:
        value = float(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"not a number: {text}") from None
    if not (math.isfinite(value) and value >= 1.0 and value == int(value)):
        raise argparse.ArgumentTypeError(f"not a positive whole number: {text}")
    return int(value)


def _steps(text: str) -> int:
    """At least 2 steps: the time between two steps needs them."""
    value = _count(text)
    if value < 2:
        raise argparse.ArgumentTypeError(f"at least 2 steps are needed, got {text}")
    return value


def _threads(text: str) -> int:
    value = _count(text)
    if value > MAX_THREADS:
        raise argparse.ArgumentTypeError(f"at most {MAX_THREADS} threads are possible, got {text}")
    return value


def _share(text: str) -> float:
    try:
        value = float(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"not a number: {text}") from None
    if not 0.0 < value < 1.0:
        raise argparse.ArgumentTypeError(f"not between 0 and 1: {text}")
    return value


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    parser.add_argument("--measure", nargs="+", choices=MEASURES, default=list(MEASURES))
    parser.add_argument("--cells", nargs="+", type=_count, default=[1_000_000])
    parser.add_argument("--steps", type=_steps, default=10)
    parser.add_argument("--cores", nargs="+", choices=CORES, default=list(CORES))
    parser.add_argument("--threads", nargs="+", type=_threads, default=[1, 2, 4])
    parser.add_argument("--metal-share", type=_share, default=0.2, help="of the box, by volume")
    parser.add_argument("--json", type=Path, default=None, help="also write the results here")
    args = parser.parse_args(argv)
    if args.json is not None and not args.json.parent.is_dir():
        parser.error(f"--json: no such folder: {args.json.parent}")
    return args


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
    rows = []
    for case in make_cases(args):
        print(f"running {case}", file=sys.stderr)
        rows.append(run_isolated(case))
    for measure in args.measure:
        print(f"{measure}, {args.steps} steps, {args.metal_share:.0%} of the box is metal\n")
        print(results_table(measure, rows) + "\n")
    if args.json is not None:
        args.json.write_text(json.dumps(rows, indent=2) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
