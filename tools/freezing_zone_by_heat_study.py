"""Study of a freezing zone measure that weights the enthalpy curve by heat (issue #2708).

Usage::

    uv run python tools/freezing_zone_by_heat_study.py run old|new DIR [INDEX ...]
    uv run python tools/freezing_zone_by_heat_study.py report old|new DIR

``run`` stores, for each metal cell, today's width of the freezing zone and the error of the local
solidification time against 32 voxels across the wall. ``report`` compares the measures. ``old``
are the cases of ``local_time_study.py``, ``new`` those written down before they were run. All
materials are fictitious. See ``docs/measurements/freezing-zone-by-heat.md``.
"""

from __future__ import annotations

import argparse
import importlib
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from numpy.typing import NDArray

from mrfoundry.mesh import MaterialCategory
from mrfoundry.solid import ObservedRun
from mrfoundry.solid.grid_check import HEATED_LAYER_QUANTITY, HEATED_METAL_LAYER_QUANTITY
from mrfoundry.solid.metal_gradient import freezing_ends_j_per_m3, freezing_width_k

study = importlib.import_module("local_time_study")

type Array = NDArray[np.float64]

TODAY = 4.0
GOOD, BAD = 5.0, 15.0
"""Percent. 9 of 10 cells within the first make a good run; more than 1 of 10 above the second, a
bad one."""


def new_cases() -> list[object]:
    """Written down before any of them was run."""
    top = study.LIQUIDUS_K
    # 30 % of the heat within 1 K, 20 K below the liquidus, in a range of 60 K.
    peritectic = {top - 60.0: 1.0, top - 21.0: 0.6, top - 20.0: 0.3, top: 0.0}
    # A tenth of the heat in the last 90 of 120 K.
    tail = {top - 120.0: 1.0, top - 30.0: 0.9, top: 0.0}

    def eutectic(share: float) -> dict[float, float]:
        return {top - 60.0: 1.0, top - 59.5: 1.0 - share, top: 0.0}

    case = study.Case
    return [
        case("plate, h 800, peritectic step", study.plate(), peritectic, 800.0),
        case("cube, peritectic step", study.cube(), peritectic),
        case("plate at a chill, peritectic step", study.beside_a_chill(), peritectic),
        case("plate, h 800, eutectic 5 %", study.plate(), eutectic(0.05), 800.0),
        case("joint, eutectic 5 %", study.joint(), eutectic(0.05)),
        case("cube, eutectic 15 %", study.cube(), eutectic(0.15)),
        case("plate at a chill, eutectic 15 %", study.beside_a_chill(), eutectic(0.15)),
        case("plate, h 800, eutectic 40 %", study.plate(), eutectic(0.4), 800.0),
        case("joint, eutectic 40 %", study.joint(), eutectic(0.4)),
        case("cube, long tail", study.cube(), tail),
        case("plate at a chill, long tail", study.beside_a_chill(), tail),
        case("plate, h 1500, 30 K", study.plate(), study.straight(30.0), 1500.0),
    ]


def excess(step_k: Array, curve: Array) -> Array:
    """How much longer the local time is expected to be, in %, for each temperature step per voxel.

    ``curve`` holds the temperatures and the heat fractions of the freezing range. A part of the
    range that spans dT and releases the share dh of the heat lasts as long as the front takes for
    dT in the exact field, and about dh of the time to cross a voxel on a grid too coarse for it.
    The square root joins the two limits, and the sum over all parts does not depend on how the
    range is divided. An even range that is n voxels wide gives sqrt(1 + 1 / n**2) - 1.
    """
    span_k, share = np.diff(curve)
    total = np.sqrt(span_k**2 + (share * step_k[:, None]) ** 2).sum(axis=1)
    return np.asarray(100.0 * (total / span_k.sum() - 1.0), dtype=np.float64)


@dataclass(frozen=True, eq=False)
class Run:
    """What is stored of one run."""

    name: str
    voxels: Array
    error: Array
    curve: Array
    width_k: float
    grid_warning: bool

    @property
    def expected(self) -> Array:
        """:func:`excess` of each cell, NaN where the gradient is not known."""
        with np.errstate(divide="ignore"):
            return excess(self.width_k / self.voxels, self.curve)

    @property
    def high(self) -> float:
        """The error that 9 of 10 cells do not exceed."""
        return float(np.percentile(self.error, 90.0))


def compute(case: object, folder: Path, name: str) -> None:
    """Run one case on three grids and store it."""
    seen: list[ObservedRun] = []
    start = study.Widths.start

    def keep(self: object, run: ObservedRun) -> None:
        seen.append(run)
        start(self, run)

    study.Widths.start = keep
    fine, _ = study.run(case, study.FINE)
    fine_s = study._local_time_s(fine)
    for refinement in (1, 2, 4):
        result, voxels = study.run(case, refinement)
        table = seen[-1].metal_table
        solid, liquid = freezing_ends_j_per_m3(table)
        nodes = table.node_enthalpy_j_per_m3
        heat = np.concatenate([[solid], nodes[(nodes > solid) & (nodes < liquid)], [liquid]])
        local_s = study._local_time_s(result)
        error = 100.0 * (local_s / study._mean_over(fine_s, local_s.shape) - 1.0)
        grid = {HEATED_LAYER_QUANTITY, HEATED_METAL_LAYER_QUANTITY}
        np.savez(
            folder / f"{name}-{4 * refinement:02d}.npz",
            name=f"{case.name} | {4 * refinement}",  # type: ignore[attr-defined]
            voxels=voxels.astype(np.float64),
            error=error[result.domain.mask_of(MaterialCategory.CASTING)],
            curve=np.array([table.temperature_k(heat), (heat - solid) / (liquid - solid)]),
            width_k=freezing_width_k(table),
            grid_warning=any(w.quantity in grid for w in result.warnings),
        )
    study.Widths.start = start


def load(folder: Path, part: str) -> list[Run]:
    """The stored runs of a part."""
    runs = []
    for path in sorted(folder.glob(f"{part}-*.npz")):
        with np.load(path) as data:
            runs.append(
                Run(
                    str(data["name"]),
                    data["voxels"],
                    data["error"],
                    data["curve"],
                    float(data["width_k"]),
                    bool(data["grid_warning"]),
                )
            )
    return runs


def report(runs: Sequence[Run], limits: Sequence[float]) -> list[str]:
    """One line per run, and the two numbers of the rule for each limit."""
    head = " | ".join(f"above {limit:g} (%)" for limit in limits)
    lines = [
        f"| case | voxels | median error (%) | 9 of 10 below (%) | today (%) | {head} | "
        "grid warning |",
        "|---" * (6 + len(limits)) + "|",
    ]

    def flagged(run: Run, limit: float) -> float:
        return 100.0 * float(np.mean(run.expected > limit))

    for run in runs:
        new = " | ".join(f"{flagged(run, limit):.3g}" for limit in limits)
        today = 100.0 * float(np.mean(run.voxels < TODAY))
        lines.append(
            f"| {run.name} | {np.median(run.error):+.3g} | {run.high:+.3g} | {today:.3g} | {new} | "
            f"{'yes' if run.grid_warning else 'no'} |"
        )
    good = [r for r in runs if r.high <= GOOD and np.any(r.voxels < TODAY)]
    bad = [r for r in runs if r.high > BAD]
    lines += ["", f"Runs: {len(runs)}. Today's warning in good runs: {len(good)}. Bad: {len(bad)}."]
    for limit in limits:
        silent = sum(flagged(run, limit) == 0.0 for run in good)
        missed = [run.name for run in bad if flagged(run, limit) == 0.0]
        lines.append(f"Limit {limit:g} %: silent in {silent} good runs, in bad ones: {missed}.")
    return lines


def main(arguments: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.partition("\n")[0])
    parser.add_argument("action", choices=("run", "report"))
    parser.add_argument("part", choices=("old", "new"))
    parser.add_argument("folder", type=Path)
    parser.add_argument("numbers", nargs="*", type=float)
    given = parser.parse_args(arguments)
    if given.action == "run":
        cases = study.cases("all") + study.cases("step") if given.part == "old" else new_cases()
        for index in map(int, given.numbers or range(len(cases))):
            compute(cases[index], given.folder, f"{given.part}-{index:02d}")
    else:
        print("\n".join(report(load(given.folder, given.part), given.numbers or [3.0])))
    return 0


if __name__ == "__main__":
    sys.exit(main())
