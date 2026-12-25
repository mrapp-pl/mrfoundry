"""What a run costs in parts, twice: set-up, 1000 fill fields, one flow field, whole pour at once.

uv run python -m quasistatic.timing 4 8 16
"""

from __future__ import annotations

import sys
import time

import numpy as np
from common.cases import CASTINGS

from quasistatic.solver import make_solver


def main() -> None:
    print("case n open_cells setup_s fields_1000_s flow_field_s direct_s bytes_per_cell cg")
    for n in map(int, sys.argv[1:] or ["4"]):
        for name, build in CASTINGS.items():
            case = build(n)
            for _ in range(2):
                marks = [time.perf_counter()]
                solver = make_solver(case)
                marks.append(time.perf_counter())
                for i in range(1, 1001):
                    solver.advance(case.end_time_s * i / 1000)
                marks.append(time.perf_counter())
                solver = make_solver(case)
                flow = []
                for share in (0.1, 0.3, 0.5, 0.7):
                    solver.advance(case.end_time_s * share)
                    begin = time.perf_counter()
                    solver.velocity_m_per_s  # noqa: B018
                    flow.append(time.perf_counter() - begin)
                begin = time.perf_counter()
                make_solver(case).advance(case.end_time_s)
                direct = time.perf_counter() - begin
                setup, fields = np.diff(marks)
                size = solver.memory_bytes / case.cell_type.size
                print(
                    f"{name} {n} {case.open.sum()} {setup:.3f} {fields:.3f} {np.mean(flow):.3f} "
                    f"{direct:.3f} {size:.0f} {solver.flow_iterations / 4:.0f}",
                    flush=True,
                )


if __name__ == "__main__":
    main()
