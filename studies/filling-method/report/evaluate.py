"""Turn the raw records of all runs into data/summary.json and the tables of the report.

python -m report.evaluate            # from studies/filling-method
"""

from __future__ import annotations

import itertools
import json
import math
from pathlib import Path
from typing import Any

import numpy as np
from common.cases import CASTINGS

ROOT = Path(__file__).resolve().parent.parent
G = 10.0


def _series(record: dict[str, Any], key: str) -> Any:
    return np.array(record["history"][key], dtype=float)


def _case_series(record: dict[str, Any], key: str) -> Any:
    return np.array([row[key] for row in record["history"]["case"]], dtype=float)


def _energy_growth(record: dict[str, Any]) -> float:
    """Largest rise of the total energy above an earlier value, over the energy scale."""
    total = _series(record, "kinetic_over_density_m5_per_s2") + _series(
        record, "potential_over_density_m5_per_s2"
    )
    fallen = np.maximum(0.0, total - np.minimum.accumulate(total))
    return float(fallen.max() / abs(total[0]))


def _period(t: Any, x: Any) -> tuple[float, float]:
    """Mean period and the amplitude kept per period, from zero crossings and extremes."""
    s = np.nonzero((x[1:] >= 0) != (x[:-1] >= 0))[0]
    # Only while the swing is alive: noise around zero would add crossings.
    alive = np.array([np.abs(x[i:]).max() > 0.05 * np.abs(x[0]) for i in s], dtype=bool)
    s = s[alive]
    cross = t[s] + (t[s + 1] - t[s]) * x[s] / (x[s] - x[s + 1])
    if cross.size < 3:
        return float("nan"), float("nan")
    period = 2 * float(np.diff(cross).mean())
    peaks = [np.abs(x[a:b]).max() for a, b in itertools.pairwise(s) if b > a]
    keep = (peaks[-1] / peaks[0]) ** (2 / (len(peaks) - 1)) if len(peaks) > 1 else float("nan")
    return period, float(keep)


def evaluate(record: dict[str, Any]) -> dict[str, Any]:
    """The numbers of one run that can be compared with a reference or another method."""
    name, info = record["case"], record["info"]
    t = _series(record, "time_s")
    out: dict[str, Any] = {
        "volume_error": record["volume_error_over_liquid"],
        "min_fill": float(_series(record, "min_fill").min()),
        "max_fill": float(_series(record, "max_fill").max()),
        "max_speed_m_per_s": float(_series(record, "max_speed_m_per_s").max()),
    }
    if name == "rest":
        out["pressure_error"] = record["history"]["case"][-1]["pressure_error_share"]
        out["last_speed_m_per_s"] = record["history"]["max_speed_m_per_s"][-1]
    elif name == "slot":
        out |= record["history"]["case"][-1]
    elif name == "falling_block":
        z = np.array(record["history"]["center_m"], dtype=float)[:, 2]
        before = t < 0.9 * info["touch_time_s"]
        i = int(np.nonzero(before)[0][-1])
        fall = G * t[i] ** 2 / 2
        out["fall_error"] = (info["center0_m"] - z[i]) / fall - 1
        out["energy_growth"] = _energy_growth(record)
    elif name == "u_oscillation":
        x = _case_series(record, "left_level_m") - _case_series(record, "right_level_m")
        period, keep = _period(t, x)
        out["period_error"] = period / info["period_s"] - 1
        out["amplitude_kept_per_period"] = keep
    elif name == "u_vessel":
        last = t > 0.8 * t[-1]
        left = _case_series(record, "left_level_m")[last]
        right = _case_series(record, "right_level_m")[last]
        out["swing_at_end_m"] = float(np.abs(left - right).max())
        kept = record["history"]["outflow_m3"][-1] / record["dx_m"] / (2 * 0.012)
        out["level_error_m"] = float((left + right).mean() / 2 - info["level_m"] + kept)
        out["outflow_share"] = record["history"]["outflow_m3"][-1] / info["volume_m3"]
    elif name == "drain":
        level = _case_series(record, "level_m")
        middle = (t > 0.15 * t[-1]) & (t < 0.7 * t[-1])
        ratio = _case_series(record, "jet_speed_m_per_s") / _case_series(
            record, "jet_exact_m_per_s"
        )
        out["jet_speed_ratio"] = float(ratio[middle].mean())
        floor = info["hole_z_m"]
        root = np.sqrt(np.maximum(level - floor, 0.0))
        slope = np.polyfit(t[middle], root[middle], 1)[0]
        out["discharge_coefficient"] = float(
            -slope * 2 * info["tank_area_m2"] / (info["hole_area_m2"] * math.sqrt(2 * G))
        )
    elif name == "jet":
        late = t > 0.6 * t[-1]
        out["force_ratio"] = float(_case_series(record, "force_over_exact")[late].mean())
        out["force_spread"] = float(_case_series(record, "force_over_exact")[late].std())
        out["stagnation_ratio"] = float(_case_series(record, "stagnation_over_exact")[late].mean())
    elif name == "column_collapse":
        front = _case_series(record, "front_m")
        a = info["a_m"]
        there = np.nonzero(front >= 6 * a * 0.999)[0]
        out["wall_time_units"] = (
            float(t[there[0]] / info["wall_time_unit_s"]) if there.size else None
        )
        half = np.nonzero(front >= 3 * a * 0.999)[0]
        out["front_3a_time_units"] = (
            float(t[half[0]] / info["wall_time_unit_s"]) if half.size else None
        )
        out["energy_growth"] = _energy_growth(record)
    if name in CASTINGS:
        out["filled_share"] = record["filled_share"]
        volume = _series(record, "volume_m3")
        cavity = record["open_cells"] * record["dx_m"] ** 3
        full = np.nonzero(volume >= 0.95 * cavity)[0]
        out["time_95_s"] = float(t[full[0]]) if full.size else None
        out["ideal_fill_time_s"] = info.get("ideal_fill_time_s")
        out["largest_enclosed_air_share"] = float(_series(record, "enclosed_air_m3").max() / cavity)
        out["meeting_center_m"] = record["meeting_center_m"]
        middle = (t > 0.2 * t[-1]) & (t < 0.7 * t[-1])
        for gate in record["history"]["gates"][0]:
            rows = [g[gate] for g in record["history"]["gates"]]
            flow = np.array([r["flow_over_area_m_per_s"] for r in rows])
            speed = np.array([r["metal_speed_m_per_s"] for r in rows])
            out[f"gate_{gate}_flow_m_per_s"] = float(flow[middle].mean())
            wet = np.array([r["wet_share"] for r in rows]) > 0.5
            out[f"gate_{gate}_peak_m_per_s"] = float(np.abs(speed[wet]).max(initial=0.0))
    return out


def on_coarse_grid(field: Any, n: int, coarse: int = 4) -> Any:
    """A field of a casting without its first layers, averaged to ``coarse`` cells per wall."""
    k = n // coarse
    inner = field[1:, 1:, 1:]
    shape = [s // k for s in inner.shape]
    inner = inner[: shape[0] * k, : shape[1] * k, : shape[2] * k]
    blocks = inner.reshape(shape[0], k, shape[1], k, shape[2], k)
    known = ~np.isnan(blocks)
    count = known.sum((1, 3, 5))
    total = np.where(known, blocks, 0.0).sum((1, 3, 5))
    return np.where(count > 0, total / np.maximum(count, 1), np.nan)


def arrival_difference(a: Any, b: Any, scale_s: float) -> dict[str, float]:
    """Two arrival fields on the same grid: mean difference over the pour time, and rank order."""
    m = tuple(slice(0, min(p, q)) for p, q in zip(a.shape, b.shape, strict=True))
    x, y = a[m].ravel(), b[m].ravel()
    both = ~np.isnan(x) & ~np.isnan(y)
    x, y = x[both], y[both]
    rank = np.corrcoef(np.argsort(np.argsort(x)), np.argsort(np.argsort(y)))[0, 1]
    return {
        "mean_abs_over_pour": float(np.abs(x - y).mean() / scale_s),
        "p95_over_pour": float(np.percentile(np.abs(x - y), 95) / scale_s),
        "rank_correlation": float(rank),
        "cells_of_one_only": float((np.isnan(a[m]) != np.isnan(b[m])).sum() / max(1, both.sum())),
    }


def main() -> None:
    summary: dict[str, Any] = {"runs": {}, "symmetry": {}, "arrival": {}}
    fields: dict[tuple[str, str, int], Any] = {}
    for path in sorted((ROOT / "data").glob("*/*.json")):
        method, stem = path.parent.name, path.stem
        record = json.loads(path.read_text())
        if stem.startswith("symmetry_"):
            summary["symmetry"][f"{method}/{stem[9:]}"] = max(record.values())
            continue
        keep = ["options", "shape", "open_cells", "dx_m", "end_time_s", "steps", "wall_clock_s"]
        keep += ["seconds_per_open_cell_and_step", "bytes_per_grid_cell"]
        summary["runs"][f"{method}/{stem}"] = {k: record[k] for k in keep} | evaluate(record)
        name, _, rest = stem.rpartition("_n")
        archive = ROOT / "out" / method / f"{stem}.npz"
        if name in CASTINGS and rest.isdigit() and archive.exists():
            with np.load(archive) as data:
                fields[method, name, int(rest)] = on_coarse_grid(data["arrival_s"], int(rest))
            summary["runs"][f"{method}/{stem}"]["pour_scale_s"] = record["info"][
                "ideal_fill_time_s"
            ]
    for (method, name, n), field in fields.items():
        scale = summary["runs"][f"{method}/{name}_n{n}"]["pour_scale_s"]
        for (other, name2, n2), field2 in fields.items():
            if name2 == name and (
                (other == method and n2 == 2 * n) or (n2 == n and other > method)
            ):
                key = f"{name}: {method} n{n} - {other} n{n2}"
                summary["arrival"][key] = arrival_difference(field, field2, scale)
    text = json.dumps(summary, indent=1, default=float)
    (ROOT / "data" / "summary.json").write_text(text + "\n")
    print(len(summary["runs"]), "runs")


if __name__ == "__main__":
    main()
