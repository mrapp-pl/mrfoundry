"""Tables from the records in data/lbm, and the measurements that the harness has no field for.

uv run python -m lbm.study table [tag]      one line per record
uv run python -m lbm.study compare          filling order on two grids -> data/lbm/compare.json
uv run python -m lbm.study duct             friction in a full duct -> data/lbm/duct.json
uv run python -m lbm.study sweep            options one at a time -> data/lbm/sweep.json
uv run python -m lbm.study extra            effective viscosity, walls without friction,
                                            lattice speed and threads -> data/lbm/extra.json
"""

from __future__ import annotations

import itertools
import json
import sys
from pathlib import Path
from typing import Any

import numpy as np
from common.case import Case, CellType
from common.cases import CASES, CASTINGS
from common.post import front_meetings
from common.run import run_case
from scipy import ndimage

import lbm.solver

DATA = Path(__file__).resolve().parent.parent / "data" / "lbm"
G = 10.0


def summary(r: dict[str, Any]) -> dict[str, Any]:
    """The numbers of one record that the answer of its case is judged by."""
    h, info, name = r["history"], r["info"], r["case"]
    t = np.array(h["time_s"])
    case = {k: np.array([c[k] for c in h["case"]]) for k in h["case"][0]}
    out: dict[str, Any] = {
        "steps": r["steps"],
        "wall_s": round(r["wall_clock_s"], 2),
        "ns_cell_step": round(r["seconds_per_open_cell_and_step"] * 1e9, 1),
        "vol_err": f"{r['volume_error_over_liquid']:.1e}",
        "top_speed": round(max(h["max_speed_m_per_s"]), 3),
        "fill_range": (round(min(h["min_fill"]), 3), round(max(h["max_fill"]), 3)),
    }
    if name == "slot":
        out |= {k: round(float(v[-1]), 5) for k, v in case.items()}
    if name == "rest":
        out["pressure_error"] = f"{case['pressure_error_share'].max():.1e}"
        out["top_speed"] = f"{max(h['max_speed_m_per_s']):.1e}"
    if name == "falling_block":
        z = np.array([c[2] for c in h["center_m"]])
        fall = info["center0_m"] - z
        free = t < 0.95 * info["touch_time_s"]
        error = fall[free] - 0.5 * G * t[free] ** 2
        out["fall_error_over_gap"] = f"{np.abs(error).max() / (0.5 * G * t[free][-1] ** 2):.1e}"
        out["energy_growth"] = round(energy_growth(h), 4)
    if name == "drain":
        out["mean_jet_over_exact"] = round(drain_ratio(t, case), 3)
        flow = -np.array([g["hole"]["flow_over_area_m_per_s"] for g in h["gates"]])
        speed = np.sqrt(2 * G * np.maximum(case["level_m"] - info["hole_z_m"], 1e-9))
        part = (t > 0.15 * t[-1]) & (t < 0.6 * t[-1])
        out["discharge"] = round(float((flow / speed)[part].mean()), 3)
        out["end_level_m"] = round(float(case["level_m"][-1]), 4)
    if name == "jet":
        part = t > 0.6 * t[-1]
        for k in case:
            v = case[k][part]
            out[k] = (round(float(v.mean()), 3), round(float(v.std()), 3))
    if name == "u_vessel":
        out["levels_over_exact"] = tuple(
            round(float(case[k][-20:].mean()) / info["level_m"], 4)
            for k in ("left_level_m", "right_level_m")
        )
        out["volume_over_exact"] = round(h["volume_m3"][-1] / info["volume_m3"], 6)
        out["out_m3_share"] = round(h["outflow_m3"][-1] / info["volume_m3"], 4)
    if name == "u_oscillation":
        out |= swing(t, case["left_level_m"] - case["right_level_m"], info)
    if name == "column_collapse":
        unit = info["wall_time_unit_s"]
        hit = np.nonzero(case["front_m"] >= 6 * info["a_m"] - 1e-9)[0]
        front = np.interp([unit, 2 * unit, 3 * unit], t, case["front_m"]) / info["a_m"]
        out["front_at_1_2_3_units"] = front.round(2).tolist()
        out["wall_hit_units"] = round(float(t[hit[0]]) / unit, 2) if hit.size else None
        out["energy_growth"] = round(energy_growth(h), 4)
    if name in CASTINGS:
        out["filled"] = round(r["filled_share"], 4)
        out["last_arrival_s"] = round(r["last_arrival_s"], 3)
        ideal = info.get("ideal_fill_time_s")
        out["last_over_ideal"] = round(r["last_arrival_s"] / ideal, 3) if ideal else None
        meet = r["meeting_center_m"]
        out["meeting_m"] = [round(x, 4) for x in meet] if meet else None
        out["air_end_mm3"] = round(h["enclosed_air_m3"][-1] * 1e9, 1)
        out["outflow_share"] = round(h["outflow_m3"][-1] / max(h["inflow_m3"][-1], 1e-30), 3)
        for gate in h["gates"][0]:
            flow = np.array([g[gate]["flow_over_area_m_per_s"] for g in h["gates"]])
            speed = np.array([g[gate]["metal_speed_m_per_s"] for g in h["gates"]])
            part = t < r["last_arrival_s"]
            out[f"gate_{gate}"] = {
                "mean_flow": round(float(flow[part].mean()), 3),
                "top_speed": round(float(speed.max()), 3),
            }
    return out


def energy_growth(h: dict[str, Any]) -> float:
    """Largest rise of the total energy above an earlier value, over the energy at the start."""
    total = np.array(h["kinetic_over_density_m5_per_s2"]) + np.array(
        h["potential_over_density_m5_per_s2"]
    )
    return float((total - np.minimum.accumulate(total)).max() / total[0])


def drain_ratio(t: Any, case: dict[str, Any]) -> float:
    part = (t > 0.15 * t[-1]) & (t < 0.6 * t[-1]) & (case["jet_exact_m_per_s"] > 0)
    return float((case["jet_speed_m_per_s"][part] / case["jet_exact_m_per_s"][part]).mean())


def swing(t: Any, difference: Any, info: dict[str, Any]) -> dict[str, Any]:
    """Period from the zero crossings and amplitude ratio per period from the extremes."""
    s = np.sign(difference)
    at = np.nonzero(s[1:] * s[:-1] < 0)[0]
    zero = t[at] - difference[at] * (t[at + 1] - t[at]) / (difference[at + 1] - difference[at])
    if len(zero) < 3:
        return {"period_over_exact": None, "crossings": len(zero)}
    period = 2 * float(np.polyfit(np.arange(len(zero)), zero, 1)[0])
    peaks = [float(np.abs(difference[a : b + 1]).max()) for a, b in itertools.pairwise(at)]
    peaks = [float(abs(difference[0])), *peaks]
    decay = (peaks[-1] / peaks[0]) ** (2 / (len(peaks) - 1))
    return {
        "period_over_exact": round(period / info["period_s"], 4),
        "amplitude_kept_per_period": round(decay, 3),
    }


def table(tag: str) -> None:
    for name in CASES:
        for n in (4, 8, 16):
            path = DATA / f"{name}_n{n}{tag}.json"
            if path.exists():
                print(name, n, summary(json.loads(path.read_text())))


def compare(name: str, coarse: int, fine: int) -> dict[str, Any]:
    """Filling order of one casting on two grids: arrival times on the cells of the coarse one."""
    root = DATA.parent.parent / "out" / "lbm"
    case, other = CASES[name](coarse), CASES[name](fine)
    ratio = fine // coarse
    out: dict[str, Any] = {"case": name, "n": (coarse, fine)}
    for kind in ("arrival_s", "settled_s"):
        a = np.load(root / f"{name}_n{coarse}.npz")[kind]
        b = np.load(root / f"{name}_n{fine}.npz")[kind]
        # One layer of walls lies around the cavity on both grids and is left out.
        shape = [min(s - 1, (t - 1) // ratio) for s, t in zip(a.shape, b.shape, strict=True)]
        inner = b[tuple(slice(1, 1 + ratio * s) for s in shape)]
        blocks = inner.reshape(*[v for s in shape for v in (s, ratio)])
        mean = blocks.mean(axis=(1, 3, 5))
        same = a[tuple(slice(1, 1 + s) for s in shape)]
        both = np.isfinite(mean) & np.isfinite(same)
        x, y = same[both], mean[both]
        rank = np.corrcoef(x.argsort().argsort(), y.argsort().argsort())[0, 1]
        out[kind] = {
            "cells_compared": float(both.sum() / case.open.sum()),
            "mean_difference_over_fill_time": float(
                np.abs(x - y).mean() / case.info["ideal_fill_time_s"]
            ),
            "largest_difference_over_fill_time": float(
                np.abs(x - y).max() / case.info["ideal_fill_time_s"]
            ),
            "rank_correlation": float(rank),
        }
        ridges = {}
        for n, c, t in ((coarse, case, a), (fine, other, b)):
            reach = max(2, round(0.006 / c.dx_m))
            ridge = front_meetings(c, t, reach, c.end_time_s / 1000)
            label, count = ndimage.label(ridge, np.ones((3, 3, 3)))
            size = np.bincount(label.ravel())[1:]
            ridges[n] = [
                {
                    "volume_mm3": float(size[k] * (c.dx_m * 1e3) ** 3),
                    "center_mm": ((np.argwhere(label == k + 1).mean(0) + 0.5) * c.dx_m * 1e3)
                    .round(1)
                    .tolist(),
                }
                for k in np.argsort(-size)[:4]
            ]
            ridges[f"{n} count"] = count
        out[kind]["ridges"] = ridges
    return out


OFF: dict[str, dict[str, float]] = {
    "default": {},
    "surface halfway along the link": {"surface_correction": 0},
    "gradient not filtered": {"gradient_filter": 1},
    "mean fill on every link": {"wet_links": 0},
    "excess mass to all sides": {"aimed_excess": 0},
    "films keep their pressure": {"loose_spray": 0},
    "light cells pull fully": {"light_neighbors": 0},
    "light cells pull by share": {"light_neighbors": 1},
    "drag at slip edges": {"free_edges": 0},
    "loose cells do not fly": {"hop_droplets": 0},
    "Smagorinsky 0": {"smagorinsky": 0},
    "Smagorinsky 0.05": {"smagorinsky": 0.05},
    "Smagorinsky 0.17": {"smagorinsky": 0.17},
    "bulk rate 1.9": {"bulk_rate": 1.9},
    "odd rate 1.9": {"odd_rate": 1.9},
    "odd rate from magic": {"odd_rate": 0},
}
"""The repairs of the free surface and the tuning numbers, changed one at a time."""


def measured(name: str, n: int, options: dict[str, Any], slip: bool = False) -> dict[str, Any]:
    """Summary and lattice totals of one run; ``slip`` takes the friction off all walls."""
    case = CASES[name](n)
    if slip:
        case.cell_type[case.cell_type == CellType.WALL] = CellType.SLIP
    solvers = []
    original = lbm.solver.make_solver

    def keep(c: Any, **o: Any) -> Any:
        solvers.append(original(c, **o))
        return solvers[-1]

    lbm.solver.make_solver = keep
    try:
        record, _ = run_case("lbm", case, options)
    except FloatingPointError as error:
        return {"case": name, "n": n, "options": options, "failed": str(error)}
    finally:
        lbm.solver.make_solver = original
    s = solvers[0]
    speed = case.velocity_scale_m_per_s
    length = case.dx_m * n
    nu = s.units.viscosity_m2_per_s(s.stats["mean_viscosity"])
    return {
        "case": name,
        "n": n,
        "options": options,
        "slip_walls": slip,
        **summary(record),
        "lattice": s.stats,
        "mean_viscosity_m2_per_s": nu,
        "molecular_viscosity_m2_per_s": case.kinematic_viscosity_m2_per_s,
        "effective_reynolds": speed * length / nu,
        "molecular_reynolds": speed * length / case.kinematic_viscosity_m2_per_s,
    }


def sweep() -> None:
    cases = (("falling_block", 8), ("jet", 8), ("drain", 4), ("u_oscillation", 8), ("plate", 4))
    rows = []
    for label, options in OFF.items():
        for name, n in cases:
            rows.append({"label": label, **measured(name, n, options)})
            print(label, short(rows[-1]), flush=True)
    (DATA / "sweep.json").write_text(json.dumps(rows, indent=1) + "\n")


def extra() -> None:
    runs: list[tuple[str, int, dict[str, Any], bool]] = []
    runs += [(c, n, {}, False) for c in CASTINGS for n in (4, 8)]
    runs += [(c, n, {}, True) for c in ("plate", "sprue_plate") for n in (4, 8)]
    runs += [
        (c, n, {"lattice_speed": v}, False)
        for c, n in (
            ("u_oscillation", 8),
            ("falling_block", 8),
            ("column_collapse", 8),
            ("ring", 4),
        )
        for v in (0.2, 0.1, 0.05, 0.025)
    ]
    runs += [("plate", 8, {"threads": 2}, False)]
    rows = []
    for name, n, options, slip in runs:
        rows.append(measured(name, n, options, slip))
        print(short(rows[-1]), flush=True)
    (DATA / "extra.json").write_text(json.dumps(rows, indent=1) + "\n")


def duct() -> None:
    """Friction in a full square duct of 12 mm, periodic, driven by 4 m/s2 along x.

    Friction factor f = 2 g D / U^2 from the balance of push and wall friction, U = mean speed.
    """
    width, push = 0.012, 4.0
    rows = []
    for n, options in (
        (4, {}),
        (8, {}),
        (16, {}),
        (4, {"smagorinsky": 0.05}),
        (8, {"smagorinsky": 0.05}),
        (4, {"smagorinsky": 0.0}),
        (8, {"smagorinsky": 0.0}),
    ):
        cells = np.zeros((4 * n, n + 2, n + 2), np.uint8)
        cells[:, [0, -1]] = cells[:, :, [0, -1]] = CellType.WALL
        case = Case(
            "duct",
            width / n,
            cells,
            (cells == 0) * 1.0,
            2.0,
            gravity_m_per_s2=(push, 0.0, 0.0),
            periodic=(True, False, False),
            velocity_scale_m_per_s=1.6,
            velocity0_m_per_s=(0.5, 0.0, 0.0),
        )
        solver = lbm.solver.make_solver(case, **options)
        speeds = []
        for k in range(101):
            solver.advance(1.5 + 0.005 * k)
            speeds.append(float(solver.velocity_m_per_s[..., 0][case.open].mean()))
        speed = float(np.mean(speeds))
        nu = solver.units.viscosity_m2_per_s(solver.stats["mean_viscosity"])
        rows.append(
            {
                "n": n,
                "options": options,
                "mean_speed_m_per_s": speed,
                "change_during_the_mean": (speeds[-1] - speeds[0]) / speed,
                "friction_factor": 2 * push * width / speed**2,
                "reynolds": speed * width / case.kinematic_viscosity_m2_per_s,
                "mean_viscosity_m2_per_s": nu,
                "speed_cuts": solver.stats["speed_cuts"],
            }
        )
        print(json.dumps(rows[-1]), flush=True)
    (DATA / "duct.json").write_text(json.dumps(rows, indent=1) + "\n")


def short(row: dict[str, Any]) -> dict[str, Any]:
    if "lattice" not in row:
        return row
    s = row["lattice"]
    out = {k: v for k, v in row.items() if k not in ("lattice", "slip_walls", "vol_err")}
    out["slip"] = row["slip_walls"]
    out["density"] = (round(s["min_density"], 3), round(s["max_density"], 3))
    out |= {"cuts": s["speed_cuts"], "moved_far": round(s["mass_moved_far"], 2)}
    out["liquid_cells"] = s["liquid_cells"]
    return {k: float(f"{v:.3g}") if isinstance(v, float) else v for k, v in out.items()}


if __name__ == "__main__":
    command = sys.argv[1] if len(sys.argv) > 1 else "table"
    if command == "table":
        table(sys.argv[2] if len(sys.argv) > 2 else "")
    elif command == "compare":
        rows = [compare(name, 4, 8) for name in CASTINGS] + [compare("ring", 8, 16)]
        (DATA / "compare.json").write_text(json.dumps(rows, indent=1) + "\n")
        for row in rows:
            print(json.dumps(row))
    elif command == "duct":
        duct()
    elif command == "sweep":
        sweep()
    else:
        extra()
