"""Small cases that could fool the quasi-static models. Every value is FICTITIOUS.

uv run python -m quasistatic.check
"""

from __future__ import annotations

from typing import Any

import numpy as np
from common.case import Case, CellType
from common.post import enclosed_air

from quasistatic import traps
from quasistatic.solver import make_solver

DX_M = 0.003
SPEED_M_PER_S = 0.5
KINDS = {
    ".": CellType.OPEN,
    "#": CellType.SLIP,
    "I": CellType.INLET,
    "O": CellType.OUTFLOW,
}
Regions = dict[str, Any]


def drawn(name: str, picture: str, end_time_s: float) -> tuple[Case, Regions]:
    """A flat case from a drawing (x to the right, z upward). Digits mark open regions."""
    rows = [list(line.strip()) for line in picture.strip().splitlines()][::-1]
    text = np.array(rows).T[:, None, :]
    kinds = np.vectorize(lambda t: int(KINDS.get(t, CellType.OPEN)))(text).astype(np.uint8)
    case = Case(
        name, DX_M, kinds, np.zeros(kinds.shape), end_time_s,
        inlet_velocity_m_per_s=(0.0, 0.0, -SPEED_M_PER_S), velocity_scale_m_per_s=2.0,
    )  # fmt: skip
    return case, {str(d): text == str(d) for d in range(10) if (text == str(d)).any()}


# One inlet cell brings one cell of metal every DX_M / SPEED_M_PER_S = 6 ms.
CELL_S = DX_M / SPEED_M_PER_S

CASCADE = """
##I######O#
#1111.....#
#1111.....#
#1111#2222#
#1111#2222#
#1111#2222#
#1111#2222#
###########
"""

TWIN = """
########I########
#...............#
#1##...###...##2#
#1#############2#
#1#############2#
#1#############2#
#################
"""

SHIFTED = """
#######I#########
#...............#
#1#############2#
#1#############2#
#1#############2#
#################
"""

OVERHANG = """
#I#####O#
#.#111#.#
#.#111#.#
#.......#
#.......#
#########
"""

CLOSED = OVERHANG.replace("O", "#")

NARROW = """
##I#######O#
#1111##2222#
#1111##2222#
#1111##2222#
#1111##2222#
#1111##2222#
#1111..2222#
############
"""


def shares(case: Case, regions: Regions, time_s: float, **options: Any) -> dict[str, float]:
    """Metal in each region, in cells."""
    solver = make_solver(case, **options)
    solver.advance(time_s)
    fill = solver.fill
    result = {k: round(float(fill[r].sum()), 3) for k, r in regions.items()}
    total = (solver.inflow_m3 - solver.outflow_m3) / case.dx_m**3
    result["all"] = round(float(fill.sum()), 3)
    result["balance"] = float(f"{fill.sum() - total:.1e}")
    return result


def main() -> None:
    models: list[dict[str, Any]] = [{"model": m} for m in ("combined", "pools", "potential")]
    drawings = {
        "cascade (1 fills to its rim, then 2)": (CASCADE, (10, 16, 20, 24, 30)),
        "twin drops at equal distance": (TWIN, (14, 18)),
        "twin drops, one farther by 1 cell": (SHIFTED, (4, 6, 18)),
        "overhang (region 1 has no vent)": (OVERHANG, (14, 22, 40)),
        "closed cavity of 24 cells, no vent": (CLOSED, (40,)),
        "narrow passage between two chambers": (NARROW, (12, 26, 40)),
    }
    for title, (picture, times) in drawings.items():
        case, regions = drawn(title, picture, 60 * CELL_S)
        print(f"\n{title}")
        for options in models:
            for cells in times:
                row = shares(case, regions, cells * CELL_S, **options)
                print(f"  {options['model']:9s} after {cells:3d} cells of metal: {row}")
    case, regions = drawn("overhang", OVERHANG, 60 * CELL_S)
    solver = make_solver(case)
    for cells in range(1, 30):
        solver.advance(cells * CELL_S)
        air = enclosed_air(case, solver.fill)
        if air:
            found = air[0]["volume_m3"] / case.dx_m**3
            print(f"\noverhang: air cut off after {cells} cells of metal, {found:.1f} cells of air")
            break
    case, regions = drawn("narrow", NARROW, 60 * CELL_S)
    solver = make_solver(case)
    solver.advance(20 * CELL_S)
    solver.velocity_m_per_s  # noqa: B018  (starts the interval of the mean)
    solver.advance(26 * CELL_S)
    speed = float(solver.velocity_m_per_s[5, 0, 1, 0])
    print(f"narrow passage: {speed:.2f} m/s through 3 mm, driven by no difference of level")
    print("\ncases that failed in the review (quasistatic/traps.py)")
    failed = 0
    for name, text, good in traps.rows():
        failed += not good
        print(f"  {'ok  ' if good else 'FAIL'} {name}: {text}", flush=True)
    if failed:
        raise SystemExit(f"{failed} cases failed")


if __name__ == "__main__":
    main()
