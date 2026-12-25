"""Runs of the graded grid (``graded_grid.py``) and its tables, for the solver speed study.

Usage::

    uv run python tools/solid_speed/graded_study.py PART [options]

Parts: ``plate`` (one dimension, how many fine layers, and finer sand), ``interface`` (order of the
error at a face between two levels), ``count`` (cells of both variants at any voxel size), ``cases``
(the brackets against the present solver), ``finer`` (the reverse idea in 3D) and ``speed``. All
materials are fictitious (``cases.py``).
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from collections.abc import Sequence
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from typing import Any

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))

from cases import (  # type: ignore[import-not-found]
    CASTING,
    CHILL,
    FILL,
    RISER,
    SAND,
    SAND_CONTACT_W_PER_M2_K,
    TABLE,
    Case,
    make_domain,
    make_materials,
    make_outer,
    make_thermocouples,
    radial,
    study,
    variants,
)
from graded_grid import (  # type: ignore[import-not-found]
    GradedGrid,
    GradedUpdateStep,
    Grading,
    count_cells,
)
from outcome import Outcome, compare, run_case  # type: ignore[import-not-found]

from mrfoundry.mesh import MaterialDomain
from mrfoundry.solid import (
    ConductionProblem,
    NativeUpdateStep,
    OuterConditions,
    RunSettings,
    Side,
    SymmetryPlane,
    ThermalState,
    Thermocouple,
    simulate_solidification,
)
from mrfoundry.solid.conduction import step_limit
from mrfoundry.solid.run_setup import set_up_run

SAFETY = 0.5


def problem_of(case: Case) -> ConductionProblem:
    """The conduction problem of a case."""
    return set_up_run(make_domain(case), make_materials(case), FILL, make_outer(case)).problem


def run_graded(
    case: Case,
    grading: Grading,
    *,
    threads: int = 1,
    safety_factor: float = SAFETY,
    **settings: Any,
) -> Outcome:
    """Freeze ``case`` on the graded grid, with the thermocouples read on that grid."""
    made: list[GradedUpdateStep] = []
    step_s = settings.pop("time_step_s", None)
    if step_s is None:
        problem = problem_of(case)
        limit_s = step_limit(problem).time_step_s
        if grading.refine:
            limit_s = min(
                limit_s, float(GradedGrid(problem, [SAND], grading).step_limits_s().min())
            )
        step_s = safety_factor * limit_s

    def factory(problem: ConductionProblem) -> GradedUpdateStep:
        made.append(
            GradedUpdateStep(
                problem,
                domain=make_domain(case),
                sand_ids=[SAND],
                grading=grading,
                thermocouples=make_thermocouples(case),
                threads=threads,
            )
        )
        return made[-1]

    outcome = run_case(case, factory, time_step_s=step_s, **settings)
    step, grid = made[0], made[0].grid
    outcome.curve_time_s = np.array(step.time_s)
    outcome.curves_k = {name: np.array(values) for name, values in step.curves_k.items()}
    outcome.step_wall_s = grid.wall_s
    metal_m3 = grid.volume_m3[grid.level[np.isin(grid.material, [CASTING, RISER])]].sum()
    stored_j = grid.heat_j() - step.first_heat_j
    outcome.extra |= {
        "graded_heat_error": (stored_j - step.outer_heat_j) / (metal_m3 * 7000.0 * 250e3),
        "range_k": step.range_k,
        "graded_cells": grid.cells_per_level,
        "memory": grid.memory_bytes(),
        "time_step_s": step_s,
    }
    return outcome


def _share(value: float) -> str:
    return f"{100.0 * value:+.3f} %"


def describe(ours: Outcome, theirs: Outcome) -> str:
    """One row: the differences a user would see."""
    d = compare(ours, theirs)
    solid, curves = d["solid_time"], d["curves_max_k"]
    cells = ours.extra.get("graded_cells", [ours.extra["cells"]])
    sand = " / ".join(f"{v:.2f}" for name, v in curves.items() if name.startswith("sand"))
    metal = max(v for name, v in curves.items() if not name.startswith("sand"))
    regions = [len(x) for x in d["isolated"]]
    return (
        f"| {ours.extra['cells']} | {sum(cells)} | {_share(d['last_solid_error'])} | "
        f"{_share(solid['mean'])} | {_share(solid['p99_abs'])} | {_share(solid['max_abs'])} | "
        f"{sand} | {metal:.2f} | {_share(d['gradient']['p99_abs'])} | "
        f"{_share(d['niyama']['p99_abs'])} | {regions[0]}/{regions[1]} | "
        f"{ours.extra.get('graded_heat_error', ours.heat_error):.0e} | "
        f"{ours.steps}/{theirs.steps} |"
    )


HEAD = (
    "| case | layers | cells | graded | last time | mean | p99 | max | "
    "sand first/5/12 mm, K | metal, K | G p99 | Ny p99 | regions | heat | steps |\n"
    "|---|---|" + "---:|" * 13
)


def cases_part(args: argparse.Namespace) -> None:
    """The seven cases against the present solver on the same grid, with the same steps."""
    print(HEAD)
    for case in variants(args.voxel_mm / 1000.0):
        if args.case and case.name not in args.case:
            continue
        theirs = run_case(case, partial(NativeUpdateStep, threads=1), safety_factor=SAFETY)
        for text in args.layers:
            grading = Grading(tuple(int(n) for n in text.split(",") if n))
            ours = run_graded(case, grading)
            print(f"| {case.name} | {text} " + describe(ours, theirs), flush=True)


# ---- one dimension -------------------------------------------------------------------------


def doubled_widths_m(sand_m: float, voxel_m: float, layers: Sequence[int]) -> list[float]:
    """Widths of ``layers[0]`` cells of the voxel, then ``layers[1]`` of two voxels, and so on."""
    widths: list[float] = []
    left, size = round(sand_m / voxel_m), 1
    for count in [*layers, None]:
        while left >= size and count != 0:  # None: all that is left
            widths.append(size * voxel_m)
            left -= size
            count = None if count is None else count - 1
        size *= 2
    return [*widths, *([voxel_m] * left)]


def growing_widths_m(sand_m: float, voxel_m: float, fine: int, ratio: float) -> list[float]:
    """Widths of ``fine`` cells of the voxel, then each about ``ratio`` times the one before."""
    left = sand_m - fine * voxel_m
    count, total = 0, 0.0
    while total < left * (1 - 1e-9):
        count += 1
        total += voxel_m * ratio**count
    grown = [voxel_m * ratio**i for i in range(1, count + 1)]
    return [voxel_m] * fine + [width * left / total for width in grown]


def plate(
    wall_m: float,
    metal_voxel_m: float,
    widths_m: Sequence[float],
    contact_w_per_m2_k: float = SAND_CONTACT_W_PER_M2_K,
    times_s: Any = (),
    shells: int = 0,
) -> Any:
    """A plate in sand of the given cells, with an implicit integrator: no error of the step."""
    half_m, sand_m = wall_m / 2.0, sum(widths_m)
    metal = radial.uniform_edges_m(0.0, half_m, round(half_m / metal_voxel_m))
    sand = half_m + np.concatenate([[0.0], np.cumsum(widths_m)])
    if shells:  # the reference
        metal = radial.graded_edges_m(half_m, 0.0, shells, study.REFERENCE_GRADING)[::-1]
        sand = radial.graded_edges_m(half_m, half_m + sand_m, shells, study.REFERENCE_GRADING)
    sand_m = sand[-1] - half_m
    return radial.solve(
        radial.RadialCase("plate", half_m, sand_m, contact_w_per_m2_k, study.POUR_K, study.MOLD_K),
        study.METAL,
        study.SAND,
        metal,
        sand,
        end_time_s=1e5,
        probes_m=[half_m + 0.005, half_m + 0.012],
        output_times_s=times_s,
    )


def plate_part(args: argparse.Namespace) -> None:
    """Coarser sand far away, then finer sand near the contact, in one dimension."""
    for wall_m, voxel_m, contact in (
        (0.020, 0.0050, 800.0),
        (0.020, 0.0025, 800.0),
        (0.020, 0.00125, 800.0),
        (0.020, 0.000625, 800.0),
        (0.060, 0.0025, 800.0),
        (0.020, 0.0025, 1e12),
        (0.060, 0.0025, 1e12),
    ):
        sand_m = 0.080 if wall_m < 0.05 else 0.160
        uniform = [voxel_m] * round(sand_m / voxel_m)
        exact = plate(wall_m, voxel_m, uniform, contact, shells=200)
        times = np.linspace(0.0, 2.0 * exact.solidification_time_s, 401)[1:]
        exact = plate(wall_m, voxel_m, uniform, contact, times, shells=200)
        base = plate(wall_m, voxel_m, uniform, contact, times)
        print(
            f"\nplate {wall_m * 1e3:g} mm, voxel {voxel_m * 1e3:g} mm, h {contact:g}: "
            f"{base.solidification_time_s:.3f} s, exact {exact.solidification_time_s:.3f} s"
        )
        print("| sand | cells | last time | 5 mm, K | 12 mm, K | against exact | 5 mm | 12 mm |")
        print("|---|" + "---:|" * 7)
        rows: list[tuple[str, list[float]]] = [("uniform", uniform)]
        rows += [
            (f"double {layers}", doubled_widths_m(sand_m, voxel_m, layers))
            for layers in ((2, 2), (4, 2), (4, 4), (6, 4), (8, 4), (8, 8), (12, 8))
        ]
        rows += [
            (f"double {layers}, 2 levels", doubled_widths_m(sand_m, voxel_m, (*layers, 10**6)))
            for layers in ((2,), (4,), (6,), (8,))
        ]
        rows += [
            (f"double, always {count}", doubled_widths_m(sand_m, voxel_m, (count,) * 9))
            for count in (4, 6, 8, 12, 16)
        ]
        rows += [
            (f"grow {fine} x{ratio}", growing_widths_m(sand_m, voxel_m, fine, ratio))
            for fine, ratio in ((2, 1.2), (4, 1.2), (4, 1.4), (8, 1.2))
        ]
        rows += [
            (
                f"1/{2**p} {layers}",
                doubled_widths_m(sand_m, voxel_m / 2**p, layers),
            )
            for p, layers in (
                (1, (2, 2, 2)),
                (1, (4, 2, 2)),
                (1, (8, 4, 2)),
                (2, (4, 2, 2, 2)),
                (2, (4, 4, 4, 2)),
                (2, (8, 4, 4, 2)),
                (3, (4, 4, 4, 4, 2)),
            )
        ]
        for name, widths in rows:
            found = plate(wall_m, voxel_m, widths, contact, times)
            cells = [name, str(len(widths))]
            for other in (base, exact):
                cells.append(
                    _share(found.solidification_time_s / other.solidification_time_s - 1.0)
                )
                rows_both = min(len(found.temperature_k), len(other.temperature_k))
                gap = np.abs(found.temperature_k[:rows_both] - other.temperature_k[:rows_both])
                cells += [f"{value:.2f}" for value in gap.max(axis=0)]
            print("| " + " | ".join(cells) + " |", flush=True)


# ---- counts --------------------------------------------------------------------------------


def rectilinear_count(case: Case, fine: int, ratio: float) -> int:
    """Cells of variant 1: the box of all that is not sand and ``fine`` layers stay uniform."""
    other = make_domain(case).material_ids != SAND
    total = 1
    for axis in range(3):
        used = np.flatnonzero(other.any(axis=tuple(a for a in range(3) if a != axis)))
        length = 0
        for sand in (int(used[0]), other.shape[axis] - 1 - int(used[-1])):
            kept = min(sand, fine)
            grown = growing_widths_m(float(sand), 1.0, kept, ratio) if sand > kept else [1.0] * kept
            length += len(grown)
        total *= length + int(used[-1] - used[0]) + 1
    return total


def voxel_for(cells: float, case: Case) -> float:
    """The voxel size that gives the box of ``case`` about this many cells, a part of 40 mm."""
    box_m3 = (0.120 + 2 * case.sand_m) * (0.080 + 2 * case.sand_m) * (0.128 + 2 * case.sand_m)
    return float(0.040 / round(0.040 / (box_m3 / cells) ** (1.0 / 3.0)))


def count_part(args: argparse.Namespace) -> None:
    """Cells of both variants, and the updates if each level took steps of its own."""
    print("| cells asked | sand, mm | voxel, mm | uniform | metal | grid | cells | saved |")
    print("|---|" + "---:|" * 4 + "---|" + "---:|" * 2)
    for sand_mm in args.sands:
        for cells in args.cells:
            case = Case("", 1.0, sand_m=sand_mm / 1e3)
            case = Case("", voxel_for(cells, case), sand_m=sand_mm / 1e3)
            domain = make_domain(case)
            is_sand = domain.material_ids == SAND
            total = is_sand.size
            start = f"| {cells:.0e} | {sand_mm:g} | {case.voxel_m * 1e3:.3f} | {total} | "
            start += f"{1 - np.count_nonzero(is_sand) / total:.1%} | "
            del domain
            for fine, ratio in ((4, 1.2), (8, 1.2)):
                n = rectilinear_count(case, fine, ratio)
                print(start + f"rectilinear {fine} x{ratio} | {n} | {total / n:.2f} |", flush=True)
            for text in args.layers:
                layers = tuple(int(n) for n in text.split(",") if n)
                levels = count_cells(is_sand, Grading(layers))
                n = sum(levels)
                print(start + f"blocks {text} | {n} {levels} | {total / n:.2f} |", flush=True)


# ---- the reverse idea ----------------------------------------------------------------------


@dataclass(frozen=True)
class Solid:
    """A domain with what a run needs, for grids that ``run_case`` cannot make."""

    domain: MaterialDomain
    materials: Any
    outer: OuterConditions
    points: tuple[Thermocouple, ...]


def cube(voxels: int, contact_w_per_m2_k: float) -> Solid:
    """One eighth of the cube of 40 mm of the accuracy study, in 30 mm of sand."""
    half = voxels // 2
    voxel_m = 0.020 / half
    cells = half + round(0.030 / voxel_m)
    ids = np.full((cells,) * 3, SAND, dtype=np.uint8)
    ids[(slice(None, half),) * 3] = CASTING
    middle = 1e-6  # beside the axis: the nearest cells, without a choice between two
    points = {
        "center": (middle,) * 3,
        "sand, 5 mm": (0.025, middle, middle),
        "sand, 12 mm": (0.032, middle, middle),
    }
    return Solid(
        MaterialDomain(ids, (0.0, 0.0, 0.0), (voxel_m,) * 3, TABLE),
        study.solver_materials(study.METAL, study.SAND, contact_w_per_m2_k),
        OuterConditions({side: SymmetryPlane() for side in (Side.X_MIN, Side.Y_MIN, Side.Z_MIN)}),
        tuple(Thermocouple(name, at) for name, at in points.items()),
    )


def bracket(case: Case, split: int) -> Solid:
    """A bracket with every cell cut into ``split`` cells per edge: the same staircase."""
    domain = make_domain(case)
    ids = domain.material_ids
    for axis in range(3):
        ids = np.repeat(ids, split, axis=axis)
    domain = MaterialDomain(ids, domain.origin_m, (case.voxel_m / split,) * 3, TABLE)
    return Solid(domain, make_materials(case), make_outer(case), tuple(make_thermocouples(case)))


def freeze(solid: Solid, grading: Grading, safety_factor: float) -> tuple[Any, Any, float]:
    """The result of the solver, the graded step and the time step used."""
    problem = set_up_run(solid.domain, solid.materials, FILL, solid.outer).problem
    limit_s = float(GradedGrid(problem, [SAND], grading).step_limits_s().min())
    step_s = safety_factor * min(limit_s, step_limit(problem).time_step_s)
    made: list[GradedUpdateStep] = []

    def factory(problem: ConductionProblem) -> GradedUpdateStep:
        made.append(
            GradedUpdateStep(
                problem,
                domain=solid.domain,
                sand_ids=[SAND],
                grading=grading,
                thermocouples=solid.points,
            )
        )
        return made[-1]

    result = simulate_solidification(
        solid.domain,
        solid.materials,
        initial=FILL,
        settings=RunSettings(1e4, time_step_s=step_s, stop_when_solid=True),
        outer=solid.outer,
        update_step=factory,
    )
    return result, made[0], step_s


def _grading(text: str) -> Grading:
    """``p:4,4`` is ``Grading((4, 4), p)``; ``all`` keeps sand of the base cells everywhere."""
    head, _, tail = text.rpartition(":")
    p = int(head or 0)
    if tail == "all":
        return Grading((10**4,) * p, p)
    return Grading(tuple(int(n) for n in tail.split(",") if n), p)


CUBE_GRIDS = {
    4: ("", "1:all", "1:2,2", "1:4,2", "2:all", "2:4,2", "2:4,4", "2:8,4", "3:4,4,4", "3:8,4,2"),
    8: ("", "4", "1:all", "1:4", "1:4,2", "1:8,2", "2:all", "2:4,4", "2:8,4", "3:8,4,4"),
    16: ("", "1:4,4", "1:8,4", "2:8,4,4"),
    32: ("",),
}
CUBE_REFERENCES_S = {300.0: 149.9, 3000.0: 95.1, 1e12: 88.0}
"""Extrapolated uniform grids, docs/measurements/solid-convergence.md. Not independent."""


def cube_part(args: argparse.Namespace) -> None:
    """Sand finer than the metal around a cube, against the accuracy study."""
    for contact, exact_s in CUBE_REFERENCES_S.items():
        print(f"\nh = {contact:g} W/(m2 K), reference {exact_s} s")
        print(
            "| voxels per edge | sand | cells | steps | cells x steps | last time, s | error | "
            "center, K | sand 5 mm, K | sand 12 mm, K |"
        )
        print("|---:|---|" + "---:|" * 8)
        _result, step, _ = freeze(cube(32, contact), Grading(()), args.safety)
        finest = {name: (np.array(step.time_s), values) for name, values in step.curves_k.items()}
        times = np.linspace(0.0, exact_s, 1001)
        for voxels, gradings in CUBE_GRIDS.items():
            for text in gradings:
                result, step, _ = freeze(cube(voxels, contact), _grading(text), args.safety)
                last_s = float(np.nanmax(result.solidification_time_s))
                gaps = [
                    np.max(
                        np.abs(
                            np.interp(times, step.time_s, step.curves_k[name])
                            - np.interp(times, *finest[name])
                        )
                    )
                    for name in finest
                ]
                steps = result.time_step.step_count
                print(
                    f"| {voxels} | {text or 'uniform'} | {step.grid.cells} | {steps} | "
                    f"{step.grid.cells * steps:.2e} | {last_s:.2f} | "
                    f"{_share(last_s / exact_s - 1.0)} | "
                    + " | ".join(f"{gap:.0f}" for gap in gaps)
                    + " |",
                    flush=True,
                )


def finer_part(args: argparse.Namespace) -> None:
    """Sand finer than the metal around a bracket. ``2x1:8,4``: every cell cut in 2 first."""
    case = next(c for c in variants(args.voxel_mm / 1e3) if c.name == args.case[0])
    print("| grid | cells | steps | cells x steps | last time, s | mean time, s | at 100 s, K |")
    print("|---|" + "---:|" * 6)
    for text in args.layers:
        split, _, rest = text.rpartition("x")
        result, step, _ = freeze(bracket(case, int(split or 1)), _grading(rest), args.safety)
        curves = {
            name: round(float(np.interp(100.0, step.time_s, values)), 1)
            for name, values in step.curves_k.items()
        }
        solid, steps = result.solidification_time_s, result.time_step.step_count
        print(
            f"| {text} | {step.grid.cells} {step.grid.cells_per_level} | {steps} | "
            f"{step.grid.cells * steps:.2e} | {np.nanmax(solid):.3f} | {np.nanmean(solid):.3f} | "
            f"{json.dumps(curves)} | wall {step.grid.wall_s:.0f} s",
            flush=True,
        )


# ---- the face between two levels -------------------------------------------------------------


def interface_test(cells: int, layers: tuple[int, ...], end_s: float) -> dict[str, float]:
    """Errors of ``cos(pi x) cos(pi y) cos(pi z)``, which decays at a known rate in a closed cube.

    One material of constant properties fills a cube of 1 m. A block in one corner region counts
    as "not sand", so that the levels lie around it. The gradient is oblique to their faces nearly
    everywhere. Errors are in shares of the amplitude: over the volume, the largest one, and the
    largest one in the base cells that touch a larger cell.
    """
    constant = radial.Medium(1600.0, (300.0, 1800.0), (1000.0, 1000.0), (1.0, 1.0))
    materials = make_materials(Case("", 0.004))
    materials |= {
        name: material
        for name, material in study.solver_materials(study.METAL, constant, 800.0).items()
        if name == "fictitious_sand"
    }
    model = set_up_run(
        make_domain(Case("", 0.004)), materials, FILL, make_outer(Case("", 0.004))
    ).problem
    heat, conducts = model.enthalpy_tables[SAND], model.conductivity_tables[SAND]
    ids = np.full((cells,) * 3, SAND, dtype=np.uint8)
    ids[(slice(cells // 4, cells // 2),) * 3] = CHILL
    contact = np.full((256, 256), np.inf)
    contact[1:, 1:] = 0.0
    problem = ConductionProblem(
        ids,
        (1.0 / cells,) * 3,
        {SAND: heat, CHILL: heat},
        {SAND: conducts, CHILL: conducts},
        contact,
        (),
        (300.0, 1800.0),
    )
    grid = GradedGrid(problem, [SAND], Grading(layers))
    size = 1 << grid.level.astype(np.int64)
    at_m = (grid.corner + size[:, None] / 2.0) / cells
    shape = np.prod(np.cos(np.pi * at_m), axis=1)
    grid.temperature_k[:] = 1050.0 + 700.0 * shape
    capacity = 1600.0 * 1000.0
    grid.enthalpy_j_per_m3[:] = capacity * (grid.temperature_k - 300.0)
    steps = int(np.ceil(end_s / (0.25 * grid.step_limits_s().min())))
    grid.advance(end_s / steps, steps)
    decay = np.exp(-3.0 * np.pi**2 / capacity * end_s)
    error = np.abs((grid.temperature_k - 1050.0) / 700.0 - decay * shape)
    volume = size.astype(np.float64) ** 3
    beside = np.zeros(grid.cells, dtype=np.bool_)
    for run in grid.runs[grid.runs["flags"] >= 16]:
        first = run["upper"] if run["flags"] & 4 else run["lower"]
        beside[first : first + run["count"]] = True
    return {
        "cells": float(grid.cells),
        "mean": float(np.sqrt(np.sum(volume * error**2) / np.sum(volume))),
        "max": float(error.max()),
        "beside a larger cell": float(error[beside].max()) if beside.any() else 0.0,
    }


def interface_part(_: argparse.Namespace) -> None:
    """Order of the error with levels at fixed places."""
    print("| base cells per edge | grid | cells | mean | order | max | order | beside | order |")
    print("|---:|---|" + "---:|" * 7)
    for name, share in (("uniform", ()), ("one level", (8,)), ("two levels", (16, 16))):
        before: dict[str, float] = {}
        last = 1
        for cells in (16, 32, 64, 96):
            if share and cells % (share[0] * 2) and cells < 2 * share[0]:
                continue
            layers = tuple(max(1, cells // part >> i) for i, part in enumerate(share))
            found = interface_test(cells, layers, 0.02 * 1.6e6)
            row = f"| {cells} | {name} {layers} | {found['cells']:.0f}"
            for key in ("mean", "max", "beside a larger cell"):
                order = (
                    np.log(before[key] / found[key]) / np.log(cells / last)
                    if before.get(key)
                    else np.nan
                )
                row += f" | {found[key]:.2e} | {order:.2f}"
            before, last = found, cells
            print(row + " |", flush=True)


# ---- speed ---------------------------------------------------------------------------------


def speed_part(args: argparse.Namespace) -> None:
    """Time of single steps of both solvers from the start of a run; best of a few."""
    case = Case("", args.voxel_mm / 1e3, sand_m=args.sand_mm / 1e3)
    problem = problem_of(case)
    size = problem.material_ids.size
    setup = set_up_run(make_domain(case), make_materials(case), FILL, make_outer(case))
    state = ThermalState(
        problem.per_cell(lambda n, _: setup.initial_enthalpy_j_per_m3[n]),
        problem.per_cell(lambda n, _: setup.initial_temperature_k[n]),
    )
    step_s = SAFETY * step_limit(problem).time_step_s
    print("| solver | threads | cells | ms per step | ns per own cell | memory, B per own cell |")
    print("|---|" + "---:|" * 5)
    for threads in args.threads:
        core = NativeUpdateStep(problem, threads=threads)
        old, new = (ThermalState(a.copy(), b.copy()) for a, b in [_pair(state)] * 2)
        walls = []
        for _ in range(args.steps):
            start = time.process_time() if args.cpu else time.perf_counter()
            core.advance(old, new, step_s)
            end = time.process_time() if args.cpu else time.perf_counter()
            walls.append(end - start)
            old, new = new, old
        best = float(np.median(walls))
        print(f"| native | {threads} | {size} | {best * 1e3:.2f} | {best / size * 1e9:.1f} | 33 |")
    for text in args.layers:
        grid = GradedGrid(problem, [SAND], Grading(tuple(int(n) for n in text.split(",") if n)))
        memory = sum(grid.memory_bytes().values()) / grid.cells
        at = tuple(grid.corner.T)
        for threads in args.threads:
            grid.enthalpy_j_per_m3[:] = state.enthalpy_j_per_m3[at]
            grid.temperature_k[:] = state.temperature_k[at]
            grid.wall_s = 0.0
            start = time.process_time()
            grid.advance(step_s, args.steps, threads)
            wall = (time.process_time() - start if args.cpu else grid.wall_s) / args.steps
            print(
                f"| blocks {text or 'none'} | {threads} | {grid.cells} | {wall * 1e3:.2f} | "
                f"{wall / grid.cells * 1e9:.1f} | {memory:.0f} | {grid.runs.size} runs, "
                f"{grid.faces / grid.runs['count'].size:.1f} faces per run",
                flush=True,
            )


def _pair(state: ThermalState) -> tuple[Any, Any]:
    return state.enthalpy_j_per_m3, state.temperature_k


def main() -> int:
    """Run one part."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "part", choices=("plate", "interface", "count", "cases", "cube", "finer", "speed")
    )
    parser.add_argument("--voxel-mm", type=float, default=4.0)
    parser.add_argument("--sand-mm", type=float, default=40.0)
    parser.add_argument("--sands", type=float, nargs="+", default=[40.0, 100.0], help="mm")
    parser.add_argument("--layers", nargs="+", default=["4,2"])
    parser.add_argument("--case", nargs="*", default=[])
    parser.add_argument("--cells", type=float, nargs="+", default=[1e6, 1e7])
    parser.add_argument("--threads", type=int, nargs="+", default=[1])
    parser.add_argument("--steps", type=int, default=20)
    parser.add_argument("--cpu", action="store_true", help="processor time, not wall time")
    parser.add_argument("--safety", type=float, default=SAFETY)
    args = parser.parse_args()
    {
        "plate": plate_part,
        "interface": interface_part,
        "count": count_part,
        "cases": cases_part,
        "cube": cube_part,
        "finer": finer_part,
        "speed": speed_part,
    }[args.part](args)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
