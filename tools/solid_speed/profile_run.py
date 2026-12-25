"""Where the time and the memory of a run go: the first part of the solver speed study.

Usage::

    uv run python tools/solid_speed/profile_run.py [--voxel-mm 2] [--threads 4] [--case plain]

Prints, over the run, which share of the cells is in which state, and how many cells of the grid
change at all: exactly (some bit of the enthalpy differs from the step before) and by more than
some temperature since time zero. Also the step limit each cell would have on its own. All
materials are fictitious (``cases.py``).
"""

from __future__ import annotations

import argparse
import sys
from functools import partial
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))

from cases import (  # type: ignore[import-not-found]
    FILL,
    Case,
    make_domain,
    make_materials,
    make_outer,
    summary,
    variants,
)

from mrfoundry.solid import (
    ConductionProblem,
    NativeUpdateStep,
    ObservedRun,
    ObservedStep,
    ObserverReport,
    RunSettings,
    simulate_solidification,
)
from mrfoundry.solid.conduction import AXES, lower_cells, upper_cells
from mrfoundry.solid.run_setup import set_up_run

BLOCK = 8
"""Edge of the blocks in which activity is counted, in cells."""


def own_limits_s(problem: ConductionProblem) -> np.ndarray:
    """The step limit of every cell on its own, with the bounds of ``step_limit``."""
    low_k, high_k = problem.temperature_range_k
    capacity = problem.per_cell(
        lambda n, _: problem.enthalpy_tables[n].minimum_heat_capacity_j_per_m3_k(low_k, high_k)
    )
    conductivity = problem.per_cell(
        lambda n, _: problem.conductivity_tables[n].maximum_w_per_m_k(low_k, high_k)
    )
    total = np.zeros(problem.shape)
    for axis in AXES:
        through = problem.inner_conductances_w_per_k(
            conductivity, axis, problem.contact_resistances_m2_k_per_w(axis)
        )
        total[lower_cells(axis)] += through
        total[upper_cells(axis)] += through
    outer = problem.outer_conductances_w_per_k(conductivity)
    for faces, through in zip(problem.outer_faces, outer, strict=True):
        total.reshape(-1)[faces.cells] += through
    with np.errstate(divide="ignore", invalid="ignore"):
        return np.where(total > 0, problem.cell_volume_m3 * capacity / total, np.inf)


class Activity:
    """Observer that counts the states of the cells at a few steps."""

    name = "activity"

    def __init__(self, every_steps: int) -> None:
        self.every_steps = every_steps
        self.rows: list[list[float]] = []
        self._count = 0

    def start(self, run: ObservedRun) -> None:
        self._run = run
        ids = run.problem.material_ids
        metal = np.zeros(ids.size, dtype=np.bool_)
        metal[run.metal_cells] = True
        self._metal = metal.reshape(ids.shape)
        self._table = run.metal_table

    def observe(self, step: ObservedStep) -> None:
        self._count += 1
        if self._count % self.every_steps != 1:
            return
        old, new = step.old, step.new
        cells = new.temperature_k.size
        metal, enthalpy = self._metal, new.enthalpy_j_per_m3
        liquid = np.count_nonzero(
            metal & (enthalpy >= self._table.fully_liquid_enthalpy_j_per_m3)  # type: ignore[operator]
        )
        solid = np.count_nonzero(
            metal & (enthalpy <= self._table.fully_solid_enthalpy_j_per_m3)  # type: ignore[operator]
        )
        changed = (enthalpy != old.enthalpy_j_per_m3) | (new.temperature_k != old.temperature_k)
        warm = np.abs(new.temperature_k - FILL.mold_temperature_k) * ~metal
        self.rows.append(
            [
                step.end_s,
                liquid / metal.sum(),
                1.0 - (liquid + solid) / metal.sum(),
                solid / metal.sum(),
                np.count_nonzero(changed) / cells,
                self._blocks(changed),
                np.count_nonzero(metal | (warm > 1e-6)) / cells,
                np.count_nonzero(metal | (warm > 1e-3)) / cells,
                np.count_nonzero(metal | (warm > 1.0)) / cells,
            ]
        )

    def _blocks(self, changed: np.ndarray) -> float:
        """Share of the cells in blocks that have to be computed: a change inside or beside."""
        padded = np.pad(changed, [(1, 1 + -n % BLOCK) for n in changed.shape])
        near = padded.copy()
        for axis in AXES:
            near |= np.roll(padded, 1, axis) | np.roll(padded, -1, axis)
        near = near[1:-1, 1:-1, 1:-1]
        shape = [n // BLOCK for n in near.shape]
        blocks = near.reshape(shape[0], BLOCK, shape[1], BLOCK, shape[2], BLOCK)
        return float(np.mean(blocks.any(axis=(1, 3, 5))))

    def finish(self) -> ObserverReport:
        return ObserverReport()


def main() -> int:
    """Run one case and print its tables."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--voxel-mm", type=float, default=2.0)
    parser.add_argument("--threads", type=int, default=4)
    parser.add_argument("--case", default="plain")
    parser.add_argument("--samples", type=int, default=16)
    parser.add_argument("--sand-mm", type=float, default=40.0)
    args = parser.parse_args()
    voxel_m = args.voxel_mm / 1000.0
    case: Case = next(c for c in variants(voxel_m) if c.name == args.case)
    if case.sand_m == Case("", voxel_m).sand_m:
        case = Case(**{**case.__dict__, "sand_m": args.sand_mm / 1000.0})
    domain, materials = make_domain(case), make_materials(case)
    print(f"{case}\n{domain.shape} = {domain.cell_count} cells, {summary(domain)}")
    problem = set_up_run(domain, materials, FILL, make_outer(case)).problem
    limits = own_limits_s(problem)
    step_s = float(limits.min())
    print("\n| Material | share of cells | own limit over the smallest: min | median | max |")
    print("|---|---:|---:|---:|---:|")
    for entry in domain.table.entries:
        mine = limits[problem.material_ids == entry.material_id] / step_s
        if mine.size:
            values = (mine.min(), float(np.median(mine)), mine.max())
            text = " | ".join(f"{value:.1f}" for value in values)
            print(f"| {entry.category} | {mine.size / limits.size:.1%} | {text} |")
    rate = np.floor(np.log2(limits / step_s)).clip(0, 6)
    print(
        "work with steps of 2^n times the smallest, over all cells every step: "
        f"{float(np.mean(2.0**-rate)):.3f}"
    )

    # The number of steps is not known before the run; a coarse guess spaces the samples.
    guess = 170.0 / (0.5 * step_s)
    activity = Activity(max(1, int(guess / args.samples)))
    result = simulate_solidification(
        domain,
        materials,
        initial=FILL,
        settings=RunSettings(1e4, stop_when_solid=True),
        outer=make_outer(case),
        observers=[activity],
        update_step=partial(NativeUpdateStep, threads=args.threads),
    )
    print(f"\n{result.time_step.step_count} steps of {result.time_step.time_step_s:.4g} s")
    print(
        "\n| t, s | liquid | freezing | solid | cells whose bits change | in blocks of 8 | "
        "metal or warmed > 1e-6 K | > 1e-3 K | > 1 K |"
    )
    print("|" + "---:|" * 9)
    for row in activity.rows:
        print(f"| {row[0]:.1f} | " + " | ".join(f"{value:.1%}" for value in row[1:]) + " |")
    mean = np.mean(np.array(activity.rows)[:, 1:], axis=0)
    print("| mean | " + " | ".join(f"{value:.1%}" for value in mean) + " |")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
