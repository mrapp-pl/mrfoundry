"""Time and memory of the fast filling solver on a fictitious casting.

Usage::

    uv run python tools/bench_filling_solver.py --cells 5e5 2e6 8e6 --threads 4
    uv run python tools/bench_filling_solver.py --cells 5e5 --threads 4 --whole

The shape is made up: a housing with ribs and a boss, two ingates, a runner and a sprue, 300 mm
high. ``--cells`` counts all cells of the grid, solid ones included. Without ``--whole`` the mold
starts half full, with metal still entering, and the steps after the first few are timed. With
``--whole`` the mold is filled from empty.
"""

from __future__ import annotations

import argparse
import time

import numpy as np
from numpy.typing import NDArray

from mrfoundry.flow import FillingProblem, FillingSolver

HEIGHT_M = 0.3
INLET_SPEED_M_PER_S = 1.0
GRAVITY_M_PER_S2 = 9.81
DENSITY_KG_PER_M3 = 7000.0
"""Fictitious."""

SKIPPED_STEPS = 5
"""The first steps after the start are not typical: the pressure has no guess to start from."""


def casting(cells: float) -> tuple[NDArray[np.bool_], NDArray[np.bool_], float]:
    """Open cells, inlet cells and voxel size of a grid of about ``cells`` cells."""
    n = round((cells / 1.5) ** (1 / 3))
    x = ((np.arange(3 * n // 2) + 0.5) / n)[:, None, None]
    y = ((np.arange(n) + 0.5) / n)[None, :, None]
    z = ((np.arange(n) + 0.5) / n)[None, None, :]

    def box(x0: float, x1: float, y0: float, y1: float, z0: float, z1: float) -> NDArray[np.bool_]:
        inside = (x > x0) & (x < x1) & (y > y0) & (y < y1) & (z > z0) & (z < z1)
        return np.asarray(inside, dtype=np.bool_)

    def pin(x0: float, radius: float, z0: float, z1: float) -> NDArray[np.bool_]:
        inside = ((x - x0) ** 2 + (y - 0.5) ** 2 < radius**2) & (z > z0) & (z < z1)
        return np.asarray(inside, dtype=np.bool_)

    metal = box(0.35, 1.42, 0.08, 0.92, 0.15, 0.8) & ~box(0.43, 1.34, 0.16, 0.84, 0.23, 0.81)
    for rib in (0.65, 0.95, 1.2):
        metal |= box(rib, rib + 0.05, 0.16, 0.84, 0.2, 0.6)
    metal |= pin(0.88, 0.13, 0.2, 0.75)
    metal |= box(0.06, 0.36, 0.44, 0.56, 0.05, 0.13) | box(0.3, 0.42, 0.2, 0.8, 0.05, 0.13)
    metal |= box(0.36, 0.42, 0.2, 0.32, 0.1, 0.2) | box(0.36, 0.42, 0.68, 0.8, 0.1, 0.2)
    metal |= pin(0.12, 0.05, 0.05, 0.97)
    inlets = np.zeros_like(metal)
    top = int(np.flatnonzero(metal.any(axis=(0, 1))).max())
    inlets[:, :, top] = metal[:, :, top]
    return metal & ~inlets, inlets, HEIGHT_M / n


def run(cells: float, threads: int, steps: int, whole: bool) -> str:
    open_cells, inlets, voxel_m = casting(cells)
    fill = np.zeros(open_cells.shape)
    if not whole:
        below = np.cumsum(open_cells.sum(axis=(0, 1)))
        half = int(np.searchsorted(below, 0.5 * below[-1])) + 1
        fill[:, :, :half] = open_cells[:, :, :half]
    solver = FillingSolver(
        FillingProblem(
            voxel_size_m=voxel_m,
            open_cells=open_cells,
            density_kg_per_m3=DENSITY_KG_PER_M3,
            gravity_m_per_s2=(0.0, 0.0, -GRAVITY_M_PER_S2),
            initial_fill=fill,
            inlet_cells=inlets,
            inlet_velocity_m_per_s=(0.0, 0.0, -INLET_SPEED_M_PER_S),
        ),
        threads=threads,
    )
    if whole:
        full_s = open_cells.sum() / inlets.sum() * voxel_m / INLET_SPEED_M_PER_S
        start = time.perf_counter()
        solver.advance(1.001 * full_s)
        wall_s = time.perf_counter() - start
        steps = solver.steps
        assert solver.full_time_s is not None
    else:
        flow = solver._flow
        flow.advance(1e3, max_steps=SKIPPED_STEPS, threads=threads)
        start = time.perf_counter()
        flow.advance(1e3, max_steps=steps, threads=threads)
        wall_s = time.perf_counter() - start
    metal = solver.state().fill.sum()
    return (
        f"| {open_cells.size / 1e6:.2f} | {open_cells.sum() / 1e6:.2f} | {metal / 1e6:.2f} "
        f"| {threads} | {steps} | {wall_s:.1f} | {1e3 * wall_s / steps:.0f} "
        f"| {solver.mean_pressure_cycles:.1f} | {solver.memory_bytes / 1e6:.0f} |"
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--cells", type=float, nargs="+", default=[5e5])
    parser.add_argument("--threads", type=int, nargs="+", default=[4])
    parser.add_argument("--steps", type=int, default=20)
    parser.add_argument("--whole", action="store_true")
    options = parser.parse_args()
    print(
        "| Cells, 1e6 | Open, 1e6 | Metal, 1e6 | Threads | Steps | s | ms per step | Cycles | MB |"
    )
    print("|---|---|---|---|---|---|---|---|---|")
    for cells in options.cells:
        for threads in options.threads:
            print(run(cells, threads, options.steps, options.whole), flush=True)


if __name__ == "__main__":
    main()
