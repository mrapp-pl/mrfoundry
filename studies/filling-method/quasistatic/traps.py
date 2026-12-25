"""The cases of REVIEW.md that the first version failed, with the answer that must come out.

uv run python -m quasistatic.traps

Every value is FICTITIOUS. ``check.py`` runs this file, too.
"""

from __future__ import annotations

import warnings
from collections.abc import Iterator
from dataclasses import replace
from typing import Any

import numpy as np
from common.case import Case, CellType, from_grid, transformed
from common.cases import drain, sprue_plate
from scipy import ndimage

from quasistatic.solver import make_solver

WIDTH_M = 0.012
MODELS = ("pools", "combined")
CAVITIES = 240
Row = tuple[str, str, bool]


def obstacle(n: int, core: bool) -> Case:
    """Metal falls 12 mm wide on the middle of an obstacle that parts a chamber 48 mm wide.

    Either a wall 6 mm thick and 36 mm high or a round core 36 mm across on a stem.
    """
    dx = WIDTH_M / n
    w, h = 4 * n, 6 * n
    ct = np.zeros((w, 1, h + 1), np.uint8)
    ct[:, :, -1] = CellType.SLIP
    ct[(w - n) // 2 : (w + n) // 2, :, -1] = CellType.INLET
    x = np.abs(np.arange(w) + 0.5 - w / 2)[:, None]
    z = (np.arange(h + 1) + 0.5)[None, :]
    solid = (x < n / 4) & (z < (2.5 if core else 3.0) * n)
    if core:
        solid |= x**2 + (z - 2.5 * n) ** 2 < (1.5 * n) ** 2
    ct[solid[:, None, :]] = CellType.SLIP
    # Metal for a layer 12 mm deep over the whole width.
    return Case(
        "obstacle", dx, ct, np.zeros(ct.shape), 4 * WIDTH_M / 0.5,
        inlet_velocity_m_per_s=(0, 0, -0.5),
    )  # fmt: skip


def left_share(case: Case, model: str) -> float:
    solver = make_solver(case, model=model)
    solver.advance(0.5 * case.end_time_s)
    f = solver.fill
    return float(f[: f.shape[0] // 2].sum() / f.sum())


def shelf() -> Case:
    """Two streams meet on a shelf over two pockets, 26 open cells (REVIEW.md, defect 2)."""
    picture = """
    #####I#####
    #.........#
    #.#######.#
    #.#######.#
    #.#######.#
    #.........#
    ###.##.####
    ###########
    """
    kinds = {".": CellType.OPEN, "#": CellType.SLIP, "I": CellType.INLET}
    rows = [[int(kinds[t]) for t in line.strip()] for line in picture.strip().splitlines()][::-1]
    ct = np.ascontiguousarray(np.array(rows, np.uint8).T[:, None, :])
    return Case("shelf", 0.003, ct, np.zeros(ct.shape), 0.3, inlet_velocity_m_per_s=(0, 0, -0.5))


def cavity(seed: int) -> Case | None:
    """A random cavity under one inlet cell, all of it connected to the inlet."""
    rng = np.random.default_rng(seed)
    shape = tuple(int(s) for s in rng.integers(3, 12, 3))
    ct = np.where(rng.random(shape) < rng.uniform(0.05, 0.45), 2, 0).astype(np.uint8)
    top = np.full((*shape[:2], 1), 2, np.uint8)
    ct = np.concatenate([ct, top], axis=2)
    i, j = (int(rng.integers(s)) for s in shape[:2])
    ct[i, j, -1], ct[i, j, -2] = CellType.INLET, CellType.OPEN
    label, _ = ndimage.label(ct == 0)
    ct[(ct == 0) & (label != label[i, j, -2])] = CellType.SLIP
    open_cells = int((ct == 0).sum())
    if open_cells < 2:
        return None
    dx = 0.001
    return Case(
        "cavity", dx, ct, np.zeros(ct.shape), open_cells * dx, inlet_velocity_m_per_s=(0, 0, -1.0)
    )  # fmt: skip


def quietly(case: Case, time_s: float, **options: Any) -> tuple[Any, list[str]]:
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        solver = make_solver(case, **options)
        solver.advance(time_s)
    return solver, [str(w.message) for w in caught]


def rows() -> Iterator[Row]:
    for model in MODELS:
        for name, core in (("wall 6 mm", False), ("round core 36 mm", True)):
            for n in (4, 8, 16):
                case = obstacle(n, core)
                turned = transformed(case, (0, 1, 2), (True, False, False))
                a, b = left_share(case, model), left_share(turned, model)
                good = abs(a - 0.5) < 1e-9 and abs(b - 0.5) < 1e-9
                yield f"{model}: {name}, n={n}", f"left {a:.3f}, mirrored {b:.3f}", good
    for model in MODELS:
        solver, _ = quietly(shelf(), 0.3, model=model)
        got = float(solver.fill.sum())
        yield f"{model}: shelf with two pockets", f"{got:.1f} of 26 cells", got > 25.999
    for model in MODELS:
        short = done = 0
        for seed in range(CAVITIES):
            case = cavity(seed)
            if case is None:
                continue
            solver, _ = quietly(case, case.end_time_s, model=model)
            done += 1
            short += float(solver.fill.sum()) < case.open.sum() - 1e-6
        yield f"{model}: random cavities", f"{short} of {done} partly empty", short == 0
    for model in MODELS:
        worst, order, flip = 0.0, (1, 0, 2), (True, False, False)
        for seed in range(CAVITIES):
            case = cavity(seed)
            if case is None:
                continue
            a, _ = quietly(case, 0.4 * case.end_time_s, model=model)
            b, _ = quietly(transformed(case, order, flip), 0.4 * case.end_time_s, model=model)
            worst = max(worst, float(np.abs(a.fill - from_grid(b.fill, order, flip)).max()))
        text = f"largest difference of a fill {worst:.1e}"
        yield f"{model}: random cavities, turned and mirrored", text, worst < 1e-9
    case = shelf()
    _, said = quietly(case, 0.6, model="pools")
    yield "metal for 100 cells into 26", f"{len(said)} warning", len(said) == 1
    volumes = []
    for end in (2.0, 20.0, 200.0):
        case = replace(sprue_plate(8), end_time_s=end)
        solver, _ = quietly(case, 0.7)
        volumes.append(float(solver.fill.sum()) / case.open.sum())
    text = ", ".join(f"{v:.4f}" for v in volumes)
    yield "sprue_plate at 0.7 s, end 2, 20, 200 s", text, np.ptp(volumes) < 1e-9
    case = shelf()
    ct = np.concatenate([case.cell_type, np.full((3, 1, 8), 2, np.uint8)])
    ct[-3:-1, :, 1:6] = CellType.OPEN
    fill = np.zeros(ct.shape)
    fill[-3:-1, :, 2:6] = 1.0
    solver, _ = quietly(replace(case, cell_type=ct, fill0=fill), 0.03)
    kept = float(solver.fill[-3:-1].sum())
    yield "8 cells in a chamber without inlet", f"{kept:.1f} kept", abs(kept - 8) < 1e-9
    case = drain(4)
    ct = case.cell_type.copy()
    ct[0, 0, -1] = CellType.INLET
    case = replace(case, cell_type=ct, inlet_velocity_m_per_s=(0, 0, -0.5))
    try:
        solver, _ = quietly(case, 0.06)
        text, good = f"{solver.inflow_m3 / case.dx_m**3:.1f} of 10 cells enter, silently", False
    except ValueError as error:
        text, good = f"refused: {error}", True
    yield "drain with an inlet", text, good


def main() -> None:
    for name, text, good in rows():
        print(f"{'ok  ' if good else 'FAIL'} {name}: {text}", flush=True)


if __name__ == "__main__":
    main()
