"""Share of the near ingate from the energy balance, NOTES.md "Split between ingates".

uv run python -m quasistatic.gates [n ...]

K and K_f are examples: TODO(source). They are not fitted to anything.
"""

from __future__ import annotations

import sys
from typing import Any

import numpy as np
from common.case import Case, CellType, Gate
from common.cases import plate_two_ingates

from quasistatic.solver import make_solver

GATE_LOSS_HEADS = 1.0
CALLS = 100


def _raised(cells: Any, n: int) -> Any:
    return np.concatenate([np.zeros((*cells.shape[:2], n), bool), cells], axis=2)


def high_runner(n: int) -> Case:
    """``plate_two_ingates`` with a runner 24 mm high and the same volume flow (REVIEW.md)."""
    case = plate_two_ingates(n)
    old = case.cell_type
    layer = old[:, :, 1:2]
    ct = np.concatenate([old[:, :, :1], np.repeat(layer, n, axis=2), old[:, :, 1:]], axis=2)
    gates = {k: Gate(g.axis, _raised(g.cells, n)) for k, g in case.gates.items()}
    speed = case.inlet_velocity_m_per_s[0] / 2
    flow = speed * (ct[0] == CellType.INLET).sum() * case.dx_m**2
    time_s = (ct == CellType.OPEN).sum() * case.dx_m**3 / flow
    return Case(
        "high_runner", case.dx_m, ct, np.zeros(ct.shape), 1.02 * time_s,
        inlet_velocity_m_per_s=(speed, 0, 0), velocity_scale_m_per_s=1.0, gates=gates,
    )  # fmt: skip


def near_share(case: Case, **options: Any) -> tuple[float, float, float, Any]:
    """Share of the near gate over the whole pour and while both gates run full."""
    solver = make_solver(case, **options)
    solver.velocity_m_per_s  # noqa: B018  (starts the first interval)
    total, full = np.zeros(2), np.zeros(2)
    worst = 0.0
    time_s = float(case.open.sum()) * case.dx_m**3 / solver.inlet_m3_per_s.sum()
    before = solver.fill
    for i in range(1, CALLS):
        solver.advance(time_s * i / CALLS)
        u = solver.velocity_m_per_s
        speeds = np.array([u[case.gates[k].cells, 2].mean() for k in ("near", "far")])
        total += speeds
        filled = np.minimum(before, solver.fill)
        if all(filled[g.cells].min() > 1 - 1e-9 for g in case.gates.values()):
            full += speeds
            q = speeds.sum() * case.gates["near"].cells.sum() * case.dx_m**2
            worst = max(worst, abs(q / solver.inlet_m3_per_s.sum() - 1))
        before = solver.fill
    return total[0] / total.sum(), full[0] / full.sum(), worst, solver


def main() -> None:
    sizes = [int(a) for a in sys.argv[1:]] or [4, 8]
    print("case n flow near_share_whole_pour near_share_both_full flow_error runner_mm2")
    for make in (plate_two_ingates, high_runner):
        for n in sizes:
            case = make(n)
            rows: list[dict[str, Any]] = [{"flow": "least_loss"}]
            rows += [
                {"flow": "energy", "gate_loss_heads": GATE_LOSS_HEADS, "junction_loss_heads": k}
                for k in (0.0, 0.5, 1.0)
            ]
            for options in rows:
                whole, full, worst, solver = near_share(case, **options)
                name = options["flow"]
                area = ""
                if name == "energy":
                    name += f" K_f={options['junction_loss_heads']}"
                    area = str([round(a * 1e6) for a in solver._network.runner_m2])
                print(
                    f"{case.name} {n} {name}: {whole:.3f} {full:.3f} {worst:.1e} {area}", flush=True
                )


if __name__ == "__main__":
    main()
