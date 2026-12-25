"""Measurements that the common harness does not make. Every material value is FICTITIOUS.

python -m vof.study <name> [<name> ...]     names: the keys of STUDIES
"""

from __future__ import annotations

import json
import math
import sys
from collections.abc import Callable
from dataclasses import replace
from typing import Any

import numpy as np
from common.case import Case, CellType, from_grid, transformed
from common.cases import CASES, CASTINGS, falling_block, rest, u_oscillation
from common.post import center_of_mass_m, energy_over_density_m5_per_s2
from common.run import ROOT, run_case
from scipy.optimize import curve_fit
from scipy.stats import spearmanr

from vof.solver import make_solver


def rest_levels() -> None:
    """Largest speed of a liquid at rest for several positions of the surface in its cell."""
    for offset in (0.0, 0.3, 0.5, 0.7):
        for tolerance in (1e-7, 1e-10):
            case = rest(8, offset)
            solver = make_solver(case, tolerance=tolerance)
            top = 0.0
            for i in range(1, 51):
                solver.advance(case.end_time_s * i / 50)
                top = max(top, float(np.abs(solver.velocity_m_per_s).max()))
            print(f"offset {offset} tolerance {tolerance:.0e}: largest speed {top:.1e} m/s")


def free_fall() -> None:
    """The falling cube at 90 % of the time to the floor: center of mass and shape."""
    for n in (4, 8, 16):
        case = falling_block(n)
        solver = make_solver(case)
        start = solver.fill.copy()
        time_s = 0.9 * case.info["touch_time_s"]
        solver.advance(time_s)
        drop = 5.0 * time_s**2
        z = center_of_mass_m(case, solver.fill)[2]
        error = (z - (case.info["center0_m"] - drop)) / case.info["edge_m"]
        cells, share = divmod(drop / case.dx_m, 1.0)
        k = int(cells)
        exact = np.roll(start, -k, 2) * (1 - share) + np.roll(start, -k - 1, 2) * share
        shape = np.abs(solver.fill - exact).sum() / start.sum()
        speed = solver.velocity_m_per_s[..., 2][solver.fill > 0]
        late = -10.0 * time_s
        print(
            f"n {n}: center error / edge {error:.1e}, shape error {shape:.1e}, "
            f"speed / (g t) {speed.min() / late:.4f} to {speed.max() / late:.4f}"
        )


def _swing(case: Case, amplitude: float, **options: Any) -> tuple[float, float]:
    n = case.shape[0] // 3
    solver = make_solver(case, **options)
    t, h = [], []
    for i in range(1, 301):
        solver.advance(case.end_time_s * i / 300)
        t.append(solver.time_s)
        h.append((solver.fill[:n].sum() - solver.fill[2 * n :].sum()) / (2 * n * n))
    period = case.info["period_s"]

    def model(x: Any, a: float, w: float, d: float, p: float) -> Any:
        return a * np.exp(-d * x) * np.cos(w * x + p)

    fit, _ = curve_fit(model, np.array(t), np.array(h), [amplitude, 2 * math.pi / period, 0.1, 0])
    return 2 * math.pi / fit[1] / period - 1, 1 - math.exp(-fit[2] * period)


def oscillation() -> None:
    """Period and damping of the U-shaped vessel against amplitude, grid, time step and scheme."""
    runs: list[tuple[int, float, dict[str, float]]] = [
        (n, a, {}) for n in (4, 8, 16) for a in (0.25, 0.125, 0.0625)
    ]
    runs += [(8, 0.25, {"cfl": 0.2, "wave_factor": 0.125}), (8, 0.25, {"order": 0})]
    for n, a, options in runs:
        case = u_oscillation(n)
        fill = np.zeros(case.shape)
        k = np.arange(case.shape[2])
        fill[:n] = np.clip((4 + a) * n - k, 0, 1)
        fill[2 * n :] = np.clip((4 - a) * n - k, 0, 1)
        fill[n : 2 * n, :, :n] = 1.0
        period, decay = _swing(replace(case, fill0=fill), a, **options)
        print(f"n {n} amplitude / width {a} {options}: period {period:+.4f}, decay {decay:.4f}")


def turned() -> None:
    """Castings and the collapsing column, turned, in the middle of the run."""
    for name in ("column_collapse", "plate", "ring", "steps"):
        case = CASES[name](4)
        time_s = 0.4 * case.end_time_s
        base = make_solver(case)
        base.advance(time_s)
        for order, flip in (((0, 1, 2), (True, True, True)), ((2, 0, 1), (False,) * 3)):
            other = make_solver(transformed(case, order, flip))
            other.advance(time_s)
            change = np.abs(from_grid(other.fill, order, flip) - base.fill).sum()
            print(f"{name} order {order} flip {flip}: {change / base.fill.sum():.1e}")
        # The same grid with a sharper pressure solution: how far tiny changes grow by themselves.
        sharp = make_solver(case, tolerance=1e-9)
        sharp.advance(time_s)
        change = np.abs(sharp.fill - base.fill).sum()
        print(f"{name} not turned, tolerance 1e-9: {change / base.fill.sum():.1e}")


def options_table() -> None:
    """Sensitivity of three cases at n = 4 to the tuning numbers."""
    changes: list[dict[str, float]] = [
        {},
        {"cfl": 0.2},
        {"order": 0},
        {"tolerance": 1e-5},
        {"tolerance": 1e-9},
        {"void_steps": 3},
        {"void_steps": 30},
        {"capped_fill": 0.8},
        {"capped_fill": 0.99},
        {"theta_min": 1e-2},
        {"static_head": 1},
    ]
    for name in ("plate_two_ingates", "sprue_plate", "column_collapse"):
        for change in changes:
            if "static_head" in change and name != "sprue_plate":
                continue
            case = CASES[name](4)
            solver = make_solver(case, **change)
            half, flow = 0.0, 0.0
            for i in range(1, 201):
                solver.advance(case.end_time_s * i / 200)
                if not half and solver.fill.sum() >= 0.8 * case.open.sum():
                    half = solver.time_s
                if "far" in case.gates:
                    c = case.gates["far"].cells
                    flow += float((solver.fill[c] * solver.velocity_m_per_s[c][:, 2]).mean())
            v = solver.numbers
            share = flow * case.end_time_s / 200 * 144e-6 / max(solver.inflow_m3, 1e-30)
            print(
                f"{name} {change}: steps {solver.steps} iterations/step "
                f"{v['iterations'] / solver.steps:.0f} 80 % full at {half:.3f} s, "
                f"far share {share:.3f}, moved {v['moved_cells']:.2f} cells, "
                f"largest excess {v['largest_excess']:.1e}",
                flush=True,
            )


def answers() -> None:
    """What the engineer reads, grid against grid, from the files that common.run has written."""
    for name in (*CASTINGS, "column_collapse", "falling_block"):
        coarse: Any = None
        for n in (4, 8, 16):
            if not (ROOT / f"data/vof/{name}_n{n}.json").exists():
                continue
            record = json.loads((ROOT / f"data/vof/{name}_n{n}.json").read_text())
            h = record["history"]
            time_s = np.array(h["time_s"])
            text = f"{name} n {n}:"
            if name in CASTINGS:
                with np.load(ROOT / f"out/vof/{name}_n{n}.npz") as data:
                    settled, cell_type = data["settled_s"], data["cell_type"]
                share = np.array(h["volume_m3"]) / (record["open_cells"] * record["dx_m"] ** 3)
                full = [
                    float(np.interp(s, share, time_s)) if share.max() >= s else math.nan
                    for s in (0.5, 0.8, 0.95)
                ]
                text += " 50/80/95 % full at " + " ".join(f"{t:.3f}" for t in full) + " s"
                for gate in h["gates"][0]:
                    v = np.array([g[gate]["flow_over_area_m_per_s"] for g in h["gates"]])
                    use = (share > 0.2) & (share < 0.9)
                    text += f"; {gate} {v[use].mean():.3f} m/s, spread {v[use].std():.3f}"
                blocks = _block_means(settled, cell_type, n // 4)
                if coarse is not None:
                    # The castings have one layer of cells more on each side, never scaled with n.
                    a, b = coarse, blocks
                    ok = np.isfinite(a) & np.isfinite(b)
                    order = spearmanr(a[ok], b[ok]).statistic
                    gap = np.abs(a[ok] - b[ok]) / full[2]
                    text += (
                        f"; against the grid before: order of filling {order:.3f}, "
                        f"time {gap.mean():.3f} mean, {np.quantile(gap, 0.95):.3f} at 95 %"
                    )
                coarse = blocks
            else:
                energy = np.array(h["kinetic_over_density_m5_per_s2"])
                energy = energy + np.array(h["potential_over_density_m5_per_s2"])
                growth = (energy - np.minimum.accumulate(energy)).max() / energy[0]
                text += (
                    f" energy at the end {energy[-1] / energy[0]:.3f}, largest growth {growth:.1e}"
                )
            print(text)


def _block_means(settled_s: Any, cell_type: Any, size: int) -> Any:
    """Time at which metal comes to stay, mean over blocks as large as a cell of the grid n = 4."""
    inner = settled_s[1:, 1:, 1:]
    use = np.isfinite(inner) & (cell_type[1:, 1:, 1:] == 0)
    shape = [s // size for s in inner.shape]
    cut = tuple(slice(0, s * size) for s in shape)
    split = (shape[0], size, shape[1], size, shape[2], size)
    total = np.where(use, inner, 0.0)[cut].reshape(split).sum(axis=(1, 3, 5))
    count = use[cut].reshape(split).sum(axis=(1, 3, 5))
    grid = np.full((44 * 2, 32 * 2, 44 * 2), np.nan)
    grid[tuple(slice(0, s) for s in shape)] = np.where(
        count * 2 >= size**3, total / np.maximum(count, 1), np.nan
    )
    return grid


def duct(n: int, pressure_pa: float = 0.0, speed_m_per_s: float = 0.0) -> Case:
    """A straight frictionless duct, full of metal, without gravity: 12 mm wide, 6 widths long.

    Metal enters along x under a pressure (from rest) or at a given speed and leaves freely.
    """
    kind = np.zeros((6 * n + 2, n, n), dtype=np.uint8)
    kind[0] = CellType.INLET if speed_m_per_s else CellType.PRESSURE_INLET
    kind[-1] = CellType.OUTFLOW
    return Case(
        name="duct",
        dx_m=0.012 / n,
        cell_type=kind,
        fill0=(kind == CellType.OPEN).astype(np.float64),
        end_time_s=2.0,
        gravity_m_per_s2=(0.0, 0.0, 0.0),
        velocity0_m_per_s=(speed_m_per_s, 0.0, 0.0),
        inlet_velocity_m_per_s=(speed_m_per_s, 0.0, 0.0),
        inlet_pressure_pa=pressure_pa,
    )


def ducts() -> None:
    """Both inlets against the exact flow in a duct without any loss. Fails when one is wrong."""
    failed = []
    pressure_pa = 700.0
    for n in (2, 4, 8):
        case = duct(n, pressure_pa=pressure_pa)
        solver = make_solver(case)
        top = math.sqrt(2.0 * pressure_pa / case.density_kg_per_m3)
        text = f"PRESSURE_INLET n {n}: speed / final speed (exact)"
        for i in range(1, 401):  # short intervals, as a step does not look at the inlet pressure
            solver.advance(case.end_time_s * i / 400)
            if i in (40, 80, 400):
                u = float(solver.velocity_m_per_s[3 * n, :, :, 0].mean()) / top
                exact = math.tanh(top * solver.time_s / (2 * 6 * 0.012))
                text += f", {u:.3f} ({exact:.3f}) at {solver.time_s:.1f} s"
        print(text)
        if abs(u - 1.0) > 0.01:
            failed.append(text)
        case = duct(n, speed_m_per_s=1.0)
        solver = make_solver(case)
        solver.advance(0.5)
        spread = float(np.abs(solver.velocity_m_per_s[1:-1] - [1.0, 0.0, 0.0]).max())
        head = float(np.abs(solver.pressure_pa).max()) / (0.5 * case.density_kg_per_m3)
        passed = solver.outflow_m3 / (0.5 * 0.012**2)
        text = (
            f"INLET n {n}: largest error of the speed {spread:.1e}, largest pressure "
            f"{head:.1e} velocity heads, outflow / exact {passed:.6f}"
        )
        print(text)
        if max(spread, head, abs(passed - 1.0)) > 1e-3:
            failed.append(text)
    if failed:
        raise SystemExit("wrong: " + "; ".join(failed))


def slip_walls() -> None:
    """The plate with a sprue without wall friction, written beside the files of common.run."""
    for n in (4, 8):
        case = CASES["sprue_plate"](n)
        case.cell_type[case.cell_type == CellType.WALL] = CellType.SLIP
        record, fields = run_case("vof", case, {})
        record["slip_walls"] = True
        (ROOT / f"data/vof/sprue_plate_n{n}_slip.json").write_text(json.dumps(record) + "\n")
        np.savez_compressed(ROOT / f"out/vof/sprue_plate_n{n}_slip.npz", **fields)
        print(f"n {n}: {record['steps']} steps, {record['wall_clock_s']:.0f} s", flush=True)


def void_time() -> None:
    """Energy growth of the collapsing column: voids that close in steps and in seconds.

    The number of equal intervals sets the step; the energy is read after every one.
    """
    for n in (4, 8):
        case = CASES["column_collapse"](n)
        fall_s = math.sqrt(2.0 * case.dx_m / 10.0)
        changes: dict[str, dict[str, float]] = {
            "10 steps": {},
            "a fall time over a cell": {"void_time_s": fall_s},
            "4 fall times": {"void_time_s": 4 * fall_s},
        }
        for label, change in changes.items():
            for steps in (1000, 4000, 16000):
                solver = make_solver(case, cfl=0.4 if steps == 1000 else 0.1, **change)
                energy = []
                for i in range(1, steps + 1):
                    solver.advance(case.end_time_s * i / steps)
                    parts = energy_over_density_m5_per_s2(
                        case, solver.fill, solver.velocity_m_per_s
                    )
                    energy.append(sum(parts))
                e = np.array(energy)
                growth = (e - np.minimum.accumulate(e)).max() / e[0]
                print(
                    f"n {n}, voids close in {label} {change}: {solver.steps} steps, "
                    f"growth {100 * growth:.2f} %, energy at the end {e[-1] / e[0]:.3f}",
                    flush=True,
                )


def scatter() -> None:
    """Spread of the sprue at n = 4 under changes that should not matter, for 3 s of pouring."""
    runs: list[tuple[int, dict[str, float]]] = [
        (1500, {}),
        (300, {}),
        (3000, {}),
        (1500, {"cfl": 0.39}),
        (1500, {"cfl": 0.41}),
        (1500, {"tolerance": 1e-8}),
    ]
    for samples, change in runs:
        case = CASES["sprue_plate"](4)
        solver = make_solver(case, **change)
        time_s, share, lost = [], [], []
        for i in range(1, samples + 1):
            solver.advance(3.0 * i / samples)
            time_s.append(solver.time_s)
            share.append(solver.fill.sum() / case.open.sum())
            lost.append(solver.outflow_m3 / max(solver.inflow_m3, 1e-30))
        text = f"{samples} samples {change}:"
        for level in (0.5, 0.8, 0.95):
            k = int(np.argmax(np.array(share) >= level))
            text += (
                f" {100 * level:.0f} % full at {time_s[k]:.3f} s, {100 * lost[k]:.0f} % lost;"
                if share[k] >= level
                else f" {100 * level:.0f} % not reached (at most {max(share):.3f});"
            )
        print(text, flush=True)


STUDIES: dict[str, Callable[[], None]] = {
    "rest": rest_levels,
    "free_fall": free_fall,
    "oscillation": oscillation,
    "turned": turned,
    "options": options_table,
    "answers": answers,
    "ducts": ducts,
    "scatter": scatter,
    "slip_walls": slip_walls,
    "void_time": void_time,
}


if __name__ == "__main__":
    for key in sys.argv[1:] or STUDIES:
        print(f"--- {key}", flush=True)
        STUDIES[key]()
