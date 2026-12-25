"""Print the tables of REPORT.md that come from data/summary.json.

python -m report.tables              # from studies/filling-method, after report.evaluate
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
CASTINGS = ("plate", "steps", "plate_two_ingates", "ring", "sprue_plate")
PAIRS = (
    ("A 4, 8", "vof n4 - vof n8"),
    ("A 8, 16", "vof n8 - vof n16"),
    ("B 4, 8", "lbm n4 - lbm n8"),
    ("B 8, 16", "lbm n8 - lbm n16"),
    ("A, B at 8", "lbm n8 - vof n8"),
    ("A, B at 16", "lbm n16 - vof n16"),
    ("A, C `pools` at 8", "pools n8 - vof n8"),
    ("A, C `combined` at 8", "quasistatic n8 - vof n8"),
)


def _short(x: float) -> str:
    return f"{x:,.0f}" if x >= 10 else f"{x:.2g}"


def arrival(summary: dict[str, Any]) -> list[str]:
    """Mean change of the fill times in percent / common part of the last tenth to fill."""
    rows = [
        "| Casting | " + " | ".join(p[0] for p in PAIRS) + " |",
        "|---" * (len(PAIRS) + 1) + "|",
    ]
    for name in CASTINGS:
        cells = []
        for _, pair in PAIRS:
            key = f"{name}: {pair}"
            if key in summary["settled"]:
                change = 100 * summary["settled"][key]["mean_abs_over_pour"]
                cells.append(f"{change:.1f} % / {summary['last_filled'][key]:.2f}")
            else:
                cells.append("-")
        rows.append(f"| {name} | " + " | ".join(cells) + " |")
    return rows


def cost(summary: dict[str, Any]) -> list[str]:
    """Steps, seconds and memory of the runs."""
    rows = [
        "| Casting | n | open cells | A: steps, s, MB | B: steps, s, MB | C: s, MB |",
        "|---|---|---|---|---|---|",
    ]
    for name in CASTINGS:
        for n in (4, 8, 16):
            cells, open_cells = [], 0
            for method, tag in (("vof", ""), ("lbm", ""), ("quasistatic", "_combined")):
                run = summary["runs"].get(f"{method}/{name}_n{n}{tag}")
                if run is None:
                    cells.append("-")
                    continue
                open_cells = run["open_cells"]
                x, y, z = run["shape"]
                memory = run["bytes_per_grid_cell"] * x * y * z / 1e6
                steps = "" if method == "quasistatic" else f"{run['steps']:,}, "
                cells.append(f"{steps}{_short(run['wall_clock_s'])}, {_short(memory)}")
            rows.append(f"| {name} | {n} | {open_cells:,} | " + " | ".join(cells) + " |")
    return rows


def main() -> None:
    summary = json.loads((ROOT / "data" / "summary.json").read_text())
    print("\n".join([*arrival(summary), "", *cost(summary)]))


if __name__ == "__main__":
    main()
