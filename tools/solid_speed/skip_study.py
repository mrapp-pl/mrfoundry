"""Measurements of prototype (c), leaving out blocks of cells (``skip_step.py``).

Usage::

    uv run python tools/solid_speed/skip_study.py bits          # same bits, every step, 7 cases
    uv run python tools/solid_speed/skip_study.py contract      # what breaks which variant
    uv run python tools/solid_speed/skip_study.py count --voxel-mm 4 --sand-mm 40
    uv run python tools/solid_speed/skip_study.py tolerance --voxel-mm 4 --case plain
    uv run python tools/solid_speed/skip_study.py speed --voxel-mm 2 --threads 1

All materials are fictitious (``cases.py``).
"""

from __future__ import annotations

import argparse
import dataclasses
import sys
import time
from functools import partial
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
from profile_run import own_limits_s  # type: ignore[import-not-found]
from scipy.ndimage import distance_transform_edt
from skip_step import BLOCK, Rule, SkipStep, Write  # type: ignore[import-not-found]

from mrfoundry.solid import (
    ConductionProblem,
    NativeUpdateStep,
    RunSettings,
    ThermalState,
    simulate_solidification,
)
from mrfoundry.solid.conduction import step_limit
from mrfoundry.solid.run_setup import set_up_run


def problem_of(case: Case) -> tuple[ConductionProblem, ThermalState, float]:
    """The problem, the initial state and the length of a step at the default safety factor."""
    setup = set_up_run(make_domain(case), make_materials(case), FILL, make_outer(case))
    problem = setup.problem
    start = ThermalState(
        problem.per_cell(lambda n, _: setup.initial_enthalpy_j_per_m3[n]),
        problem.per_cell(lambda n, _: setup.initial_temperature_k[n]),
    )
    return problem, start, 0.5 * step_limit(problem).time_step_s


def same(a: ThermalState, b: ThermalState) -> bool:
    """Whether two states have the same bits."""
    return all(
        np.array_equal(x.view(np.uint64), y.view(np.uint64))
        for x, y in (
            (a.enthalpy_j_per_m3, b.enthalpy_j_per_m3),
            (a.temperature_k, b.temperature_k),
        )
    )


def copy_of(state: ThermalState) -> ThermalState:
    """A copy of a state."""
    return ThermalState(state.enthalpy_j_per_m3.copy(), state.temperature_k.copy())


class Checked:
    """Runs the native step and others side by side and compares the bits after every step.

    Each step under test has its own two states, which are swapped as in the solver.
    """

    name = "checked"

    def __init__(self, problem: ConductionProblem, tested: list[SkipStep], junk: bool) -> None:
        self._native = NativeUpdateStep(problem)
        self.tested, self._junk = tested, junk
        self._states: list[list[ThermalState]] = []
        self.steps = 0
        self.wrong: list[int] = [0] * len(tested)

    def advance(self, old: ThermalState, new: ThermalState, time_step_s: float) -> float:
        if not self._states:
            shape = old.temperature_k.shape
            self._states = [[copy_of(old), ThermalState.empty(shape)] for _ in self.tested]
        heat_j = self._native.advance(old, new, time_step_s)
        for i, step in enumerate(self.tested):
            mine = self._states[i]
            if self._junk and step._write is Write.COPY:  # `new` may hold anything
                mine[1].enthalpy_j_per_m3.fill(np.nan)
                mine[1].temperature_k.fill(np.nan)
            its_heat_j = step.advance(mine[0], mine[1], time_step_s)
            if its_heat_j != heat_j or not same(mine[1], new):
                self.wrong[i] += 1
            mine.reverse()
        self.steps += 1
        return heat_j


def bits(args: argparse.Namespace) -> None:
    """Every step of every case, against the native step."""
    kinds = [
        (Rule.ALL, Write.COPY, 1),
        (Rule.UNCHANGED, Write.COPY, 1),
        (Rule.UNCHANGED, Write.NOTHING, 2),
        (Rule.UNIFORM, Write.COPY, 1),
    ]
    print("steps with a different bit in H, T or the outer heat; share of the cells computed")
    print("| Case | steps | " + " | ".join(f"{r.name} {w.name}" for r, w, _ in kinds) + " |")
    print("|---|---:|" + "---:|" * len(kinds))
    for case in variants(args.voxel_mm / 1000.0):
        made: list[Checked] = []

        def factory(problem: ConductionProblem, made: list[Checked] = made) -> Checked:
            tested = [SkipStep(problem, rule=r, write=w, threads=n) for r, w, n in kinds]
            made.append(Checked(problem, tested, junk=True))
            return made[-1]

        # An end time that is no multiple of the step, so the last step is shorter.
        settings = RunSettings(args.end_s, stop_when_solid=False)
        simulate_solidification(
            make_domain(case),
            make_materials(case),
            initial=FILL,
            settings=settings,
            outer=make_outer(case),
            update_step=factory,
        )
        run = made[0]
        cells = float(np.prod(run.tested[0].shape))
        columns = [
            f"{wrong}; {np.mean(step.computed) / cells:.1%}"
            for wrong, step in zip(run.wrong, run.tested, strict=True)
        ]
        print(f"| {case.name} | {run.steps} | " + " | ".join(columns) + " |", flush=True)


def contract(args: argparse.Namespace) -> None:
    """What a caller may do between two steps, and which variant gives wrong bits then."""
    problem, start, step_s = problem_of(Case("plain", args.voxel_mm / 1000.0, sand_m=0.080))
    kinds = [
        (Rule.UNCHANGED, Write.NOTHING),
        (Rule.UNCHANGED, Write.COPY),
        (Rule.UNIFORM, Write.COPY),
    ]
    print("| The caller | " + " | ".join(f"{r.name} {w.name}" for r, w in kinds) + " |")
    print("|---|" + "---|" * len(kinds))
    deeds = {
        "swaps the two states": lambda k, pair: None,
        "fills `new` with other values": lambda k, pair: pair[1].enthalpy_j_per_m3.fill(1.0),
        "gives three states in turn": None,
        "warms a cell of `old` in place": lambda k, pair: warm(pair[0]) if k == 30 else None,
        "lets 30 steps too short to change a bit precede": lambda k, pair: None,
    }

    def warm(state: ThermalState) -> None:
        cell = (3, 3, 3)
        number = int(problem.material_ids[cell])
        state.enthalpy_j_per_m3[cell] += 1e6
        state.temperature_k[cell] = problem.enthalpy_tables[number].temperature_k(
            state.enthalpy_j_per_m3[cell].reshape(1)
        )[0]

    # 400 K where the run starts at 300 K: far from the zero of the enthalpy, so that a small change
    # can be lost in rounding.
    lukewarm_k = np.maximum(start.temperature_k, 400.0)
    lukewarm = ThermalState(
        problem.per_cell(
            lambda n, cells: problem.enthalpy_tables[n].enthalpy_j_per_m3(
                lukewarm_k.reshape(-1)[cells]
            )
        ),
        lukewarm_k,
    )
    native = NativeUpdateStep(problem)
    for text, deed in deeds.items():
        answers = []
        for rule, write in kinds:
            step = SkipStep(problem, rule=rule, write=write)
            count = 3 if deed is None else 2
            begin = lukewarm if "too short" in text else start
            states = [
                copy_of(begin),
                *(ThermalState.empty(problem.shape) for _ in range(count - 1)),
            ]
            wrong = 0
            for k in range(60):
                if deed is not None:
                    deed(k, states)
                dt_s = step_s * (1e-20 if k < 30 and "too short" in text else 1.0)
                right = ThermalState.empty(problem.shape)
                right_heat_j = native.advance(states[0], right, dt_s)
                heat_j = step.advance(states[0], states[1], dt_s)
                wrong += not (same(right, states[1]) and heat_j == right_heat_j)
                states = states[1:] + states[:1]
            if "too short" in text and rule is Rule.UNCHANGED:
                print(f"cells computed in step 30 and 31: {step.computed[29]}, {step.computed[30]}")
            answers.append("right" if wrong == 0 else f"WRONG in {wrong} of 60 steps")
        print(f"| {text} | " + " | ".join(answers) + " |")


def with_sand(name: str, voxel_m: float, sand_mm: float, scale: float = 1.0) -> Case:
    """A case of ``cases.py`` with other sand."""
    case = next(c for c in variants(voxel_m) if c.name == name)
    return dataclasses.replace(case, sand_m=sand_mm / 1000.0, scale=scale)


def kept(rule: Rule, made: list[SkipStep], **options: Any) -> Any:
    """A factory that keeps the step it makes."""

    def factory(problem: ConductionProblem) -> SkipStep:
        made.append(SkipStep(problem, rule=rule, **options))
        return made[-1]

    return factory


TOLERANCES_K = (0.0, 1e-6, 1e-3, 1.0, 15.0)


class Counted(SkipStep):  # type: ignore[misc]
    """The exact rule, which also finds what the rule "closed" would compute.

    The temperatures are the exact ones here. Those of a run with "closed" differ from them by
    about the tolerance, so its blocks wake at almost the same steps.
    """

    def __init__(self, problem: ConductionProblem, *, every_steps: int, threads: int) -> None:
        super().__init__(problem, rule=Rule.UNCHANGED, write=Write.NOTHING, threads=threads)
        self._every_steps = every_steps
        blocks = [-(-n // BLOCK) for n in problem.shape]
        self.maps: dict[str, list[np.ndarray]] = {"unchanged": []}
        self._far = {t: np.zeros(blocks, dtype=np.bool_) for t in TOLERANCES_K}
        self.maps |= {f"{t:g} K": [] for t in TOLERANCES_K}

    def advance(self, old: ThermalState, new: ThermalState, time_step_s: float) -> float:
        heat_j: float = super().advance(old, new, time_step_s)
        if len(self.computed) % self._every_steps == 1 % self._every_steps:
            self.maps["unchanged"].append(self.awake())
            self._sample(old.temperature_k)
        return heat_j

    def _sample(self, temperature_k: np.ndarray) -> None:
        cold = FILL.mold_temperature_k
        pad = [(0, -n % BLOCK) for n in temperature_k.shape]
        away = np.pad(np.abs(temperature_k - cold), pad)
        a, b, c = (n // BLOCK for n in away.shape)
        parts = away.reshape(a, BLOCK, b, BLOCK, c, BLOCK)
        inside = parts.max(axis=(1, 3, 5))
        layers = [  # the largest value in the lower and in the upper layer of each axis
            (parts[:, i].max(axis=(2, 4)), parts[:, :, :, i].max(axis=(1, 4))) for i in (0, -1)
        ]
        top = [parts[..., i].max(axis=(1, 3)) for i in (0, -1)]
        for tolerance_k, awake in self._far.items():
            awake |= inside > tolerance_k
            for axis in range(3):
                low = (layers[0][axis] if axis < 2 else top[0]) > tolerance_k
                high = (layers[1][axis] if axis < 2 else top[1]) > tolerance_k
                before = tuple(slice(None, -1) if i == axis else slice(None) for i in range(3))
                after = tuple(slice(1, None) if i == axis else slice(None) for i in range(3))
                awake[before] |= low[after]
                awake[after] |= high[before]
            self.maps[f"{tolerance_k:g} K"].append(awake.copy())


def count(args: argparse.Namespace) -> None:
    """The work of a run up to the last solidification, for every rule, from one run.

    Also for a solver whose sand has local time steps or coarser cells, as a count on the state of
    the uniform one. Local steps: a block takes steps of ``2**n`` times the shortest one, after the
    cell in it with the smallest limit. Coarser cells: a cell farther than ``4 * 2**l`` cells from
    everything that is no sand counts as part of one of ``2**l`` cells an edge, at most 8.
    """
    case = with_sand(args.case, args.voxel_mm / 1000.0, args.sand_mm)
    problem, _, step_s = problem_of(case)
    step_s *= args.safety_factor / 0.5
    limits = own_limits_s(problem)
    pad = [(0, -n % BLOCK) for n in limits.shape]

    def by_block(values: np.ndarray, fill: float) -> np.ndarray:
        padded = np.pad(values.astype(np.float64), pad, constant_values=fill)
        a, b, c = (n // BLOCK for n in padded.shape)
        return padded.reshape(a, BLOCK, b, BLOCK, c, BLOCK)

    cells = by_block(np.ones(limits.shape), 0.0).sum(axis=(1, 3, 5))
    rate = np.floor(np.log2(by_block(limits, np.inf).min(axis=(1, 3, 5)) / limits.min()))
    local = 2.0 ** -rate.clip(0, 6)
    distance = distance_transform_edt(problem.material_ids == 3)
    level = np.floor(np.log2(np.maximum(distance, 4.0) / 4.0)).clip(0, 3)
    space = by_block(8.0**-level, 0.0).sum(axis=(1, 3, 5)) / cells  # cells left, of each block
    both = by_block(32.0**-level, 0.0).sum(axis=(1, 3, 5)) / cells  # and steps 4 times as long
    del limits, distance, level
    weights = {
        "uniform": np.ones_like(local),
        "local steps": local,
        "coarser cells": space,
        "both": local * both,
    }
    made: list[Counted] = []

    def factory(problem: ConductionProblem) -> Counted:
        every = max(1, int(min(170.0, args.until_s) / step_s / args.samples))
        made.append(Counted(problem, every_steps=every, threads=args.threads))
        return made[-1]

    out = run_case(
        case,
        factory,
        observe=False,
        safety_factor=args.safety_factor,
        end_time_s=args.until_s,
    )
    step, total = made[0], out.extra["cells"]
    print(
        f"\n{case.name}, {args.voxel_mm:g} mm, sand {args.sand_mm:g} mm: {total} cells, "
        f"safety factor {args.safety_factor:g}, "
        f"{out.steps} steps, end at {out.end_time_s:.1f} s; "
        f"exact rule in every step: {np.mean(step.computed) / total:.1%}; {out.step_wall_s:.0f} s\n"
    )
    print("| Rule | " + " | ".join(weights) + " | by fifths of the run | end | box at the end |")
    print("|---|" + "---:|" * (len(weights) + 3))
    alone = {name: float((w * cells).sum() / total) for name, w in weights.items()}
    print("| none | " + " | ".join(f"{alone[name]:.1%}" for name in weights) + " | | | |")
    for rule, maps in step.maps.items():
        mean = np.mean(maps, axis=0)
        columns = []
        for name, weight in weights.items():
            work = float((weight * cells * mean).sum() / total)
            columns.append(f"{work:.1%} (-{1.0 - work / alone[name]:.0%})")
        shares = np.array([(m * cells).sum() / total for m in maps])
        fifths = " ".join(f"{part.mean():.0%}" for part in np.array_split(shares, 5))
        spans = [np.flatnonzero(maps[-1].any(axis=a)) for a in ((1, 2), (0, 2), (0, 1))]
        box = np.zeros_like(maps[-1])
        box[tuple(slice(span[0], span[-1] + 1) for span in spans)] = True
        print(
            f"| {rule} | "
            + " | ".join(columns)
            + f" | {fifths} | {shares[-1]:.1%} | {(box * cells).sum() / total:.1%} |",
            flush=True,
        )


def tolerance(args: argparse.Namespace) -> None:
    """Errors against savings of the rules with a tolerance."""
    case = with_sand(args.case, args.voxel_mm / 1000.0, args.sand_mm)
    if args.case == "thin sand":
        case = next(c for c in variants(args.voxel_mm / 1000.0) if c.name == args.case)
    times = [10.0, 40.0, 100.0]
    base = run_case(case, NativeUpdateStep, output_times_s=times)
    for rule in (Rule.CLOSED, Rule.ACCOUNT):
        for tolerance_k in args.tolerances_k:
            made: list[SkipStep] = []
            ours = run_case(case, kept(rule, made, tolerance_k=tolerance_k), output_times_s=times)
            found = compare(ours, base)
            share = float(np.mean(made[0].computed)) / base.extra["cells"]
            pairs = list(
                zip(
                    ours.extra["output_temperature_k"],
                    base.extra["output_temperature_k"],
                    strict=True,
                )
            )
            field_k = max(float(np.max(np.abs(a - b))) for a, b in pairs)
            low = min(float(a.min()) for a, _ in pairs) - 300.0
            solid, niyama, gradient = found["solid_time"], found["niyama"], found["gradient"]
            curves = found["curves_max_k"]
            sand = max(v for k, v in curves.items() if k.startswith("sand"))
            metal = max(v for k, v in curves.items() if not k.startswith("sand"))
            print(
                f"| {args.case} | {rule.name} | {tolerance_k:g} | {share:.1%} "
                f"| {found['last_solid_error']:+.1e} | {solid['mean']:+.1e} "
                f"/ {solid['p99_abs']:.1e} / {solid['max_abs']:.1e} | {field_k:.2g} "
                f"| {metal:.1e} | {sand:.1e} "
                f"| {gradient['p99_abs']:.1e} | {niyama['p99_abs']:.1e} "
                f"| {len(ours.isolated)}/{len(base.isolated)} "
                f"| {ours.heat_error:.0e} / {base.heat_error:.0e} | {low:+.0e} |",
                flush=True,
            )


def speed(args: argparse.Namespace) -> None:
    """Time of a step in ns for each cell of the grid, after ``--before`` steps.

    With one thread the CPU time, which other programs disturb less than the wall time.
    """
    case = with_sand(args.case, args.voxel_mm / 1000.0, args.sand_mm)
    problem, start, step_s = problem_of(case)
    cells = float(np.prod(problem.shape))
    clock = time.process_time if args.threads == 1 else time.perf_counter
    native = NativeUpdateStep(problem, threads=args.threads)
    other = ThermalState.empty(problem.shape)
    for _ in range(args.before):
        native.advance(start, other, step_s)
        start, other = other, start
    kinds: list[tuple[str, Any]] = [
        ("native", partial(NativeUpdateStep, threads=args.threads)),
        *(
            (f"{r.name} {w.name}", partial(SkipStep, rule=r, write=w, threads=args.threads))
            for r, w in (
                (Rule.ALL, Write.COPY),
                (Rule.UNCHANGED, Write.COPY),
                (Rule.UNCHANGED, Write.NOTHING),
                (Rule.UNIFORM, Write.COPY),
            )
        ),
    ]
    print("| Step | ns per cell of the grid | cells computed |\n|---|---:|---:|")
    for name, make in kinds:
        step = make(problem)
        states = [copy_of(start), ThermalState.empty(problem.shape)]
        walls = []
        for _ in range(args.steps):
            begin = clock()
            step.advance(states[0], states[1], step_s)
            walls.append(clock() - begin)
            states.reverse()
        share = np.mean(step.computed[3:]) / cells if isinstance(step, SkipStep) else 1.0
        print(f"| {name} | {np.median(walls[3:]) / cells * 1e9:.1f} | {share:.1%} |", flush=True)


def main() -> int:
    """Run one of the measurements."""
    parser = argparse.ArgumentParser(description=__doc__)
    tasks = {f.__name__: f for f in (bits, contract, count, tolerance, speed)}
    parser.add_argument("task", choices=tasks)
    parser.add_argument("--voxel-mm", type=float, default=4.0)
    parser.add_argument("--sand-mm", type=float, default=40.0)
    parser.add_argument("--case", default="plain")
    parser.add_argument("--samples", type=int, default=60)
    parser.add_argument("--threads", type=int, default=1)
    parser.add_argument("--steps", type=int, default=20)
    parser.add_argument("--before", type=int, default=0)
    parser.add_argument("--safety-factor", type=float, default=0.5)
    parser.add_argument("--until-s", type=float, default=1e4)
    parser.add_argument("--tolerances-k", type=float, nargs="*", default=(1e-6, 1e-3, 1.0, 15.0))
    parser.add_argument("--end-s", type=float, default=200.01)
    args = parser.parse_args()
    tasks[args.task](args)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
