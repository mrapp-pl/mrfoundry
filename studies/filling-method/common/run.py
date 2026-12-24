"""Run one method on cases and write one JSON file per run.

python -m common.run vof --case plate --n 4 8 --set threads=4
"""

from __future__ import annotations

import argparse
import importlib
import json
import math
import time
from pathlib import Path
from typing import Any

import numpy as np

from common.case import Case, from_grid, transformed
from common.cases import CASES, CASTINGS
from common.post import (
    ArrivalRecorder,
    center_of_mass_m,
    enclosed_air,
    energy_over_density_m5_per_s2,
    front_meetings,
    gate_values,
    largest_meeting_m,
)

ROOT = Path(__file__).resolve().parent.parent
SAMPLES = 200
"""Samples of the whole state over a run."""
LIGHT = 5
"""Samples of the fill alone, for the arrival times, per sample of the state."""


def run_case(
    method: str, case: Case, options: dict[str, Any], samples: int = SAMPLES
) -> tuple[dict[str, Any], dict[str, Any]]:
    """The record of a run (JSON) and its fields (arrays)."""
    solver = importlib.import_module(f"{method}.solver").make_solver(case, **options)
    volume = case.dx_m**3
    fill = solver.fill
    start_volume = float(fill.sum()) * volume
    recorder = ArrivalRecorder(case, fill)
    history: dict[str, list[Any]] = {}
    clock, snapshots = 0.0, []
    for i in range(1, samples + 1):
        for j in range(1, LIGHT + 1):
            begin = time.perf_counter()
            solver.advance(case.end_time_s * (i - 1 + j / LIGHT) / samples)
            clock += time.perf_counter() - begin
            recorder.record(solver.fill, solver.time_s)
        fill, velocity, t = solver.fill, solver.velocity_m_per_s, solver.time_s
        if not (np.isfinite(fill).all() and np.isfinite(velocity).all()):
            raise FloatingPointError(f"{method} {case.name}: not finite at {t} s")
        kinetic, potential = (
            energy_over_density_m5_per_s2(case, fill, velocity) if fill.any() else (0.0, 0.0)
        )
        air = enclosed_air(case, fill)
        row = {
            "time_s": t,
            "volume_m3": float(fill.sum()) * volume,
            "inflow_m3": solver.inflow_m3,
            "outflow_m3": solver.outflow_m3,
            "max_speed_m_per_s": float(np.sqrt((velocity**2).sum(-1)).max()),
            "max_fill": float(fill.max()),
            "min_fill": float(fill.min()),
            "kinetic_over_density_m5_per_s2": kinetic,
            "potential_over_density_m5_per_s2": potential,
            "center_m": center_of_mass_m(case, fill).tolist() if fill.any() else None,
            "enclosed_air_m3": sum(a["volume_m3"] for a in air),
            "gates": gate_values(case, fill, velocity),
            "case": measure(case, fill, velocity, solver.pressure_pa),
        }
        for key, value in row.items():
            history.setdefault(key, []).append(value)
        if i % (samples // 10) == 0:
            snapshots.append((t, fill.astype(np.float32)))
    steps_done = solver.steps
    cells = int(case.open.sum())
    balance = (
        history["volume_m3"][-1]
        - start_volume
        - history["inflow_m3"][-1]
        + history["outflow_m3"][-1]
    )
    reach = max(2, round(0.006 / case.dx_m))
    meetings = front_meetings(case, recorder.arrival_s, reach, case.end_time_s / samples / LIGHT)
    record = {
        "method": method,
        "case": case.name,
        "options": options,
        "shape": case.shape,
        "open_cells": cells,
        "grid_cells": int(np.prod(case.shape)),
        "dx_m": case.dx_m,
        "end_time_s": case.end_time_s,
        "steps": steps_done,
        "wall_clock_s": clock,
        "seconds_per_open_cell_and_step": clock / max(1, steps_done) / cells,
        "bytes_per_grid_cell": solver.memory_bytes / math.prod(case.shape),
        "volume_error_m3": balance,
        "volume_error_over_liquid": balance / max(start_volume + history["inflow_m3"][-1], 1e-300),
        "info": case.info,
        "filled_share": history["volume_m3"][-1] / case.cavity_volume_m3,
        "last_arrival_s": float(np.nanmax(recorder.arrival_s)),
        "enclosed_air_at_end": enclosed_air(case, fill)[:5],
        "meeting_cells": int(meetings.sum()),
        "meeting_center_m": largest_meeting_m(case, meetings),
        "history": history,
    }
    fields = {
        "arrival_s": recorder.arrival_s,
        "settled_s": recorder.settled_s,
        "fill": fill,
        "velocity_m_per_s": velocity,
        "pressure_pa": solver.pressure_pa,
        "meetings": meetings,
        "cell_type": case.cell_type,
        "snapshot_times_s": np.array([s[0] for s in snapshots]),
        "snapshots": np.array([s[1] for s in snapshots]),
    }
    return record, fields


def measure(case: Case, fill: Any, velocity: Any, pressure: Any) -> dict[str, float]:
    """Values that belong to one case."""
    dx, rho = case.dx_m, case.density_kg_per_m3
    full = fill > 0.99
    if case.name == "rest":
        z = (np.arange(fill.shape[2]) + 0.5) * dx
        exact = rho * 10.0 * (case.info["level_m"] - z)
        error = np.abs(pressure - exact[None, None, :])[full]
        return {"pressure_error_share": float(error.max()) / (rho * 10.0 * case.info["level_m"])}
    if case.name == "slot":
        u = velocity[0, 1:-1, 0, 0]
        n = u.size
        y = (np.arange(n) + 0.5) / n
        exact = 6.0 * case.info["mean_m_per_s"] * y * (1 - y)
        return {
            "profile_error": float(np.abs(u - exact).max() / exact.max()),
            "mean_error": float(u.mean() / case.info["mean_m_per_s"] - 1),
        }
    if case.name == "jet":
        # Pressure on the plate from the two lowest cells: near a wall p = p_wall - c z**2.
        first, second = pressure[1:-1, 1:-1, 0], pressure[1:-1, 1:-1, 1]
        both = full[1:-1, 1:-1, 0] & full[1:-1, 1:-1, 1]
        p = (first + np.where(both, (first - second) / 8, 0.0)) / rho
        middle = p.shape[0] // 2
        return {
            "force_over_exact": float(p.sum()) * dx**2 / case.info["force_over_density_m4_per_s2"],
            "stagnation_over_exact": float(
                p[middle - 1 : middle + 1, middle - 1 : middle + 1].mean()
                / case.info["stagnation_over_density_m2_per_s2"]
            ),
        }
    if case.name in ("u_vessel", "u_oscillation"):
        n = fill.shape[0] // 3
        left, right = fill[:n].sum() * dx / n, fill[2 * n :].sum() * dx / n
        return {"left_level_m": float(left), "right_level_m": float(right)}
    if case.name == "drain":
        k = int(case.info["jet_z_m"] / dx)
        z0 = round(case.info["hole_z_m"] / dx)
        n = round(math.sqrt(case.info["hole_area_m2"]) / dx)
        floor = z0 + max(1, n // 4)
        level = floor * dx + fill[:, :, floor:].sum() * dx**3 / case.info["tank_area_m2"]
        f, w = fill[:, :, k], velocity[:, :, k, 2]
        speed = float(-(f * w).sum() / f.sum()) if f.sum() > 0 else 0.0
        return {
            "level_m": float(level),
            "jet_speed_m_per_s": speed,
            "jet_exact_m_per_s": math.sqrt(20.0 * max(0.0, level - (k + 0.5) * dx)),
            "jet_area_m2": float(f.sum()) * dx**2,
        }
    if case.name == "column_collapse":
        wet = np.nonzero(fill[:, 0, 0] > 0.5)[0]
        return {"front_m": float(wet.max() + 1) * dx if wet.size else 0.0}
    return {}


def symmetry_check(method: str, case: Case, options: dict[str, Any]) -> dict[str, Any]:
    """The case on mirrored and turned grids against the plain grid: mean difference of fill."""
    base = importlib.import_module(f"{method}.solver").make_solver(case, **options)
    base.advance(case.end_time_s)
    result = {}
    for order in ((0, 1, 2), (2, 0, 1), (1, 0, 2)):
        for flip in ((False,) * 3, (True, False, False), (True, True, True)):
            if order == (0, 1, 2) and not any(flip):
                continue
            other = importlib.import_module(f"{method}.solver").make_solver(
                transformed(case, order, flip), **options
            )
            other.advance(case.end_time_s)
            back = from_grid(other.fill, order, flip)
            result[f"{order}{flip}"] = float(np.abs(back - base.fill).sum() / base.fill.sum())
    return result


def _option(text: str) -> tuple[str, Any]:
    key, _, value = text.partition("=")
    try:
        return key, json.loads(value)
    except json.JSONDecodeError:
        return key, value


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("method")
    parser.add_argument("--case", nargs="+", default=list(CASES), choices=list(CASES))
    parser.add_argument("--n", nargs="+", type=int, default=[4])
    parser.add_argument("--set", nargs="*", type=_option, default=[], metavar="KEY=VALUE")
    parser.add_argument("--tag", default="", help="added to the file names")
    parser.add_argument("--symmetry", action="store_true")
    args = parser.parse_args()
    options = dict(args.set)
    data, out = ROOT / "data" / args.method, ROOT / "out" / args.method
    data.mkdir(parents=True, exist_ok=True)
    out.mkdir(parents=True, exist_ok=True)
    for name in args.case:
        for n in args.n:
            stem = f"{name}_n{n}{args.tag}"
            case = CASES[name](n)
            if args.symmetry:
                record: dict[str, Any] = symmetry_check(args.method, case, options)
                (data / f"symmetry_{stem}.json").write_text(json.dumps(record, indent=1) + "\n")
                print(stem, "symmetry", {k: f"{v:.1e}" for k, v in record.items()})
                continue
            record, fields = run_case(args.method, case, options)
            (data / f"{stem}.json").write_text(json.dumps(record) + "\n")
            np.savez_compressed(out / f"{stem}.npz", **fields)
            last = {
                k: v[-1] for k, v in record["history"].items() if k in ("case", "max_speed_m_per_s")
            }
            keys = (
                "steps",
                "wall_clock_s",
                "seconds_per_open_cell_and_step",
                "volume_error_over_liquid",
            )
            if name in CASTINGS:
                keys += ("filled_share", "last_arrival_s", "meeting_center_m")
            print(stem, {k: record[k] for k in keys}, last, flush=True)


if __name__ == "__main__":
    main()
