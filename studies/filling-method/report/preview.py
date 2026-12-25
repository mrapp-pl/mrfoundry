"""When is the order of filling without inertia (C, ``pools``) good enough?

Compares ``pools`` and plain sorting by height with both flow solvers for several ingate speeds, and
on a casting with two basins, where sorting by height must fail. Writes data/preview.json.

python -m report.preview             # from studies/filling-method, about ten minutes
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np
from common.case import Case, CellType
from common.cases import WALL_M, G, _casting, _empty, _gate, plate, ring, steps
from common.run import run_case
from report.evaluate import arrival_difference, last_filled_overlap, on_coarse_grid

ROOT = Path(__file__).resolve().parent.parent


def two_basins(n: int = 4, speed: float = 0.5) -> Case:
    """Two chambers 48 mm wide and 96 mm high behind each other, joined only above a rim of 60 mm.

    The ingate is at the floor of the first chamber. The second one fills over the rim.
    """
    dx = WALL_M / n
    ct = _empty((10 * n + 2, n + 2, 8 * n + 2), CellType.WALL)
    y = slice(1, n + 1)
    ct[n + 1 : -1, y, 1 : 8 * n + 1] = CellType.OPEN
    ct[5 * n + 1 : 6 * n + 1, y, 1 : 5 * n + 1] = CellType.WALL
    ct[1 : n + 1, y, 1 : n + 1] = CellType.OPEN
    ct[0, y, 1 : n + 1] = CellType.INLET
    ct[-n - 1 : -1, y, -1] = CellType.OUTFLOW
    gates = {"ingate": _gate(ct.shape, 0, (n, y, slice(1, n + 1)))}
    return _casting("two_basins", dx, ct, speed, n * n, gates)


def by_height(case: Case) -> Any:
    """Time to fill everything below the middle of a cell: one level for the whole casting."""
    layer = case.open.sum((0, 1)) * case.dx_m**3
    below = np.cumsum(layer) - layer / 2
    t = below / case.info["flow_m3_per_s"]
    return np.where(case.open, t[None, None, :], np.nan)


def settled(method: str, case: Case, options: dict[str, Any]) -> Any:
    """When metal comes to stay; the end of the run where it never does."""
    _, fields = run_case(method, case, options)
    t = np.where(np.isnan(fields["settled_s"]), case.end_time_s, fields["settled_s"])
    return np.where(case.open, t, np.nan)


def main() -> None:
    runs = [(plate, u, 4) for u in (0.25, 0.5, 0.6, 0.75, 0.9, 1.0, 1.5)]
    runs += [(steps, u, 4) for u in (0.25, 0.5, 0.6, 0.75, 0.9, 1.0)]
    runs += [(ring, u, 4) for u in (0.15, 0.25, 0.5)]
    runs += [(two_basins, u, n) for n in (4, 8) for u in (0.25, 0.5)]
    height_m = {"plate": 0.096, "steps": 0.072, "ring": 0.012, "two_basins": 0.096}
    rows = []
    for make, speed, n in runs:
        case = make(n, speed)
        times = {
            "A": settled("vof", case, {}),
            "B": settled("lbm", case, {}),
            "pools": settled("quasistatic", case, {"model": "pools"}),
            "height": by_height(case),
        }
        times = {k: on_coarse_grid(t, n) for k, t in times.items()}
        row: dict[str, Any] = {
            "case": case.name,
            "n": n,
            "ingate_m_per_s": speed,
            "s": speed**2 / (2 * G * height_m[case.name]),
        }
        pairs = (("pools", "A"), ("pools", "B"), ("height", "A"), ("height", "pools"), ("B", "A"))
        for a, b in pairs:
            d = arrival_difference(times[a], times[b], case.info["ideal_fill_time_s"])
            row[f"{a}-{b}"] = {
                "mean": d["mean_abs_over_pour"],
                "rank": d["rank_correlation"],
                "last": last_filled_overlap(times[a], times[b]),
            }
        rows.append(row)
        text = "  ".join(
            f"{a}-{b} {100 * row[f'{a}-{b}']['mean']:.1f}% {row[f'{a}-{b}']['rank']:.2f} "
            f"{row[f'{a}-{b}']['last']:.2f}"
            for a, b in pairs
        )
        print(f"{case.name:10s} n{n} u {speed:.2f} S {row['s']:.2f}  {text}", flush=True)
    (ROOT / "data" / "preview.json").write_text(json.dumps(rows, indent=1) + "\n")


if __name__ == "__main__":
    main()
