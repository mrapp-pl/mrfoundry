"""Measure how wrong the local solidification times are where the grid does not resolve freezing.

Usage::

    uv run python tools/local_time_study.py set      # the cases that set the limit
    uv run python tools/local_time_study.py test     # other cases, which did not
    uv run python tools/local_time_study.py all      # both, with the tables over all cells
    uv run python tools/local_time_study.py step     # a share of the heat in the last 0.1 K
    uv run python tools/local_time_study.py fine     # narrow ranges against 128 voxels

The local solidification time of a cell is the time between its liquidus and its solidus. Every
case is computed with 4, 8 and 16 voxels across the wall and compared with the same solver at 32
(128 in part ``fine``), averaged over the coarse cells. So the errors are larger than shown, much
larger for narrow ranges. They are sorted by ``LocalTimeCheck.voxels`` of
:mod:`mrfoundry.solid.local_time_check`, the width of the freezing zone in voxels.

All walls are a whole number of voxels along the grid. All materials are fictitious. The results
are in ``docs/measurements/local-solidification-time.md``.
"""

from __future__ import annotations

import argparse
import math
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from itertools import pairwise
from pathlib import Path
from typing import Any

import numpy as np
from numpy.typing import NDArray

from mrfoundry.core.materials import Layer, Material, ResolvedEntry, ResolvedMaterial
from mrfoundry.mesh import MaterialCategory, MaterialDomain, MaterialEntry, MaterialTable
from mrfoundry.solid import (
    Adiabatic,
    InstantFill,
    NativeUpdateStep,
    ObservedRun,
    ObservedStep,
    ObserverReport,
    OuterConditions,
    RunSettings,
    SolidificationResult,
    simulate_solidification,
)
from mrfoundry.solid.grid_check import HEATED_LAYER_QUANTITY, HEATED_METAL_LAYER_QUANTITY
from mrfoundry.solid.local_time_check import FREEZING_ZONE_QUANTITY, LocalTimeCheck

type Array = NDArray[np.float64]
type Ids = NDArray[np.uint8]

# Fictitious materials: every number here is made up. Metal and sand have the size of steel and
# sand and are those of docs/measurements/solid-convergence.md.
METAL, SAND, CHILL = 1, 2, 3
LIQUIDUS_K, POUR_K, MOLD_K = 1750.0, 1800.0, 300.0
WALL_M = 0.02
END_TIME_S = 1e4
FINE = 8
"""The reference has this many times the 4 voxels per wall of the coarsest grid."""

WIDTHS = (0.0, 0.25, 0.5, 1.0, 2.0, 4.0, 8.0, math.inf)


@dataclass(frozen=True)
class Case:
    """A body, given as the cells of the coarsest grid, with its alloy and contact."""

    name: str
    ids: Ids
    solid_fraction: dict[float, float]
    contact_w_per_m2_k: float = 300.0


def straight(range_k: float) -> dict[float, float]:
    """A solid fraction that falls evenly over the freezing range."""
    return {LIQUIDUS_K - range_k: 1.0, LIQUIDUS_K: 0.0}


def in_sand(metal: NDArray[np.bool_], sand: int, open_sides: Sequence[bool]) -> Ids:
    """Metal cells with sand after them along each axis, and before them where asked for.

    The other sides are cuts through the middle of the body.
    """
    pads = [
        (0, 0) if size == 1 else (sand if before else 0, sand)
        for size, before in zip(metal.shape, open_sides, strict=True)
    ]
    return np.pad(np.where(metal, METAL, SAND), pads, constant_values=SAND).astype(np.uint8)


def plate() -> Ids:
    """Half of an endless plate."""
    return in_sand(np.ones((2, 1, 1), dtype=np.bool_), 8, (False,) * 3)


def cube() -> Ids:
    """An eighth of a cube."""
    return in_sand(np.ones((2, 2, 2), dtype=np.bool_), 4, (False,) * 3)


def joint() -> Ids:
    """Half of a T of two endless plates."""
    metal = np.zeros((10, 14, 1), dtype=np.bool_)
    metal[:, :4] = True
    metal[:2] = True
    return in_sand(metal, 6, (False, True, False))


def beside_a_chill() -> Ids:
    """An endless plate between sand and a chill as thick as the plate."""
    ids = in_sand(np.ones((4, 1, 1), dtype=np.bool_), 8, (True, False, False))
    ids[4:8] = CHILL
    return ids


def _entry(prop: str, unit: str, **given: Any) -> dict[str, Any]:
    return {
        "property": prop,
        "unit": unit,
        "description": "Fictitious value of a numerical study.",
        "confidence": "low",
        "origin": "default",
        "source": "TODO(source)",
        "reason": "Fictitious: it describes no real material.",
        **given,
    }


def _scalar(prop: str, unit: str, value: float, **extra: Any) -> dict[str, Any]:
    valid = {"min": 0.0, "max": math.inf, "unit": unit}
    return _entry(prop, unit, value=value, valid_range=valid, **extra)


def _table(prop: str, unit: str, values: dict[float, float], **extra: Any) -> dict[str, Any]:
    return _entry(prop, unit, temperature_k=list(values), values=list(values.values()), **extra)


def _material(name: str, entries: Sequence[dict[str, Any]], **fields: Any) -> ResolvedMaterial:
    model = Material.model_validate(
        {
            "id": name,
            "description": "Fictitious material of a numerical study, not a real one.",
            "properties": [entry for entry in entries if "value" in entry],
            "tables": [entry for entry in entries if "values" in entry],
            **fields,
        }
    )
    return ResolvedMaterial(
        model, {e.key: ResolvedEntry(e, Layer.PUBLIC, Path(f"{name}.toml")) for e in model.entries}
    )


def _thermal(
    density_kg_per_m3: float, c_p: dict[float, float], k: dict[float, float]
) -> list[dict[str, Any]]:
    return [
        _scalar("density_solid_kg_per_m3", "kg/m3", density_kg_per_m3, at_temperature_k=MOLD_K),
        _table("specific_heat_j_per_kg_k", "J/(kg*K)", c_p),
        _table("thermal_conductivity_w_per_m_k", "W/(m*K)", k),
    ]


def _materials(case: Case) -> dict[str, ResolvedMaterial]:
    metal = _thermal(
        7000.0,
        {300.0: 500.0, 1700.0: 800.0, 1750.0: 850.0, 1800.0: 850.0},
        {300.0: 45.0, 1700.0: 28.0, 1750.0: 25.0, 1800.0: 25.0},
    )
    metal += [
        _scalar("latent_heat_j_per_kg", "J/kg", 250e3),
        _table(
            "solid_fraction", "1", {MOLD_K: 1.0, **case.solid_fraction, POUR_K: 0.0}, basis="mass"
        ),
    ]
    sand = _thermal(
        1600.0,
        {300.0: 800.0, 800.0: 1100.0, 1800.0: 1200.0},
        {300.0: 0.8, 800.0: 0.6, 1800.0: 1.4},
    )
    chill = _thermal(7200.0, {300.0: 500.0, 1800.0: 800.0}, {300.0: 45.0, 1800.0: 30.0})
    contacts = [
        _material(
            f"fictitious_alloy_on_{mold}",
            [_scalar("heat_transfer_coefficient_w_per_m2_k", "W/(m2*K)", h)],
            kind="interface",
            alloy_id="fictitious_alloy",
            mold_id=f"fictitious_{mold}",
        )
        for mold, h in (("sand", case.contact_w_per_m2_k), ("chill", 3000.0))
    ]
    made = [
        _material(
            "fictitious_alloy",
            metal,
            kind="alloy",
            family="cast_steel",
            thermal_model="cp_latent",
        ),
        _material("fictitious_sand", sand, kind="mold"),
        _material("fictitious_chill", chill, kind="mold"),
        *contacts,
    ]
    return {material.id: material for material in made}


class Widths:
    """Observer that keeps the check of the solver, whose values a run does not return."""

    name = "widths"

    def start(self, run: ObservedRun) -> None:
        """See ``StepObserver.start``."""
        self._cells = run.metal_cells
        self.check = LocalTimeCheck(run.problem, run.metal_table, run.metal_cells)

    def observe(self, step: ObservedStep) -> None:
        """See ``StepObserver.observe``."""
        after = step.new.enthalpy_j_per_m3.reshape(-1)[self._cells]
        self.check.record(step.old, step.new, after)

    def finish(self) -> ObserverReport:
        """See ``StepObserver.finish``."""
        return ObserverReport()


def run(case: Case, refinement: int) -> tuple[SolidificationResult, NDArray[np.float32]]:
    """Freeze the body on a grid that is ``refinement`` times finer; the widths go with it."""
    ids = case.ids
    for axis, size in enumerate(ids.shape):
        if size > 1:
            ids = np.repeat(ids, refinement, axis=axis)
    entries = (
        MaterialEntry(METAL, "fictitious_alloy", MaterialCategory.CASTING),
        MaterialEntry(SAND, "fictitious_sand", MaterialCategory.SAND),
        MaterialEntry(CHILL, "fictitious_chill", MaterialCategory.CHILL),
    )
    used = tuple(entry for entry in entries if np.any(ids == entry.material_id))
    widths = Widths()
    voxel_m = WALL_M / 4.0 / refinement
    materials = _materials(case)
    if CHILL not in ids:
        del materials["fictitious_chill"], materials["fictitious_alloy_on_chill"]
    result = simulate_solidification(
        MaterialDomain(ids, (0.0, 0.0, 0.0), (voxel_m,) * 3, MaterialTable(used)),
        materials,
        initial=InstantFill(POUR_K, MOLD_K),
        settings=RunSettings(END_TIME_S, stop_when_solid=True),
        outer=OuterConditions(open_metal=Adiabatic()),
        observers=[widths],
        update_step=NativeUpdateStep,
    )
    return result, widths.check.voxels


def _local_time_s(result: SolidificationResult) -> Array:
    return np.asarray(result.solidification_time_s - result.liquidus_time_s, dtype=np.float64)


def _mean_over(values: Array, shape: tuple[int, ...]) -> Array:
    """The means of a fine field over the cells of a coarser one."""
    for axis, size in enumerate(shape):
        parts = (*values.shape[:axis], size, -1, *values.shape[axis + 1 :])
        values = values.reshape(parts).mean(axis=axis + 1)
    return values


@dataclass(frozen=True, eq=False)
class Outcome:
    """The cells of one run: width of the freezing zone and error of the local time in %."""

    voxels: NDArray[np.float32]
    error: Array
    warned: bool


def compare(case: Case, finest: int = FINE) -> tuple[list[str], list[Outcome]]:
    """The rows of one case, one for each grid, and the cells behind them."""
    fine, _ = run(case, finest)
    fine_local_s = _local_time_s(fine)
    last_s = float(np.nanmax(fine.solidification_time_s))
    rows, outcomes = [], []
    for refinement in (1, 2, 4):
        result, voxels = run(case, refinement)
        metal = result.domain.mask_of(MaterialCategory.CASTING)
        local_s = _local_time_s(result)
        error = 100.0 * (local_s / _mean_over(fine_local_s, local_s.shape) - 1.0)[metal]
        last = 100.0 * (float(np.nanmax(result.solidification_time_s)) / last_s - 1.0)
        grid = {HEATED_LAYER_QUANTITY, HEATED_METAL_LAYER_QUANTITY}
        warned = any(warning.quantity in grid for warning in result.warnings)
        told = any(warning.quantity == FREEZING_ZONE_QUANTITY for warning in result.warnings)
        known = voxels[np.isfinite(voxels)]
        share = 100.0 * np.count_nonzero(known < 4.0) / voxels.size
        least = f"{known.min():.2g}" if known.size else "-"
        middle = f"{np.median(known):.2g}" if known.size else "-"
        rows.append(
            f"| {case.name} | {4 * refinement} | {last:+.1f} | {np.median(error):+.3g} | "
            f"{error.max():+.3g} | {least} | {middle} | {share:.0f} | "
            f"{'yes' if warned else 'no'} | {'yes' if told else 'no'} |"
        )
        outcomes.append(Outcome(voxels, error, warned))
    return rows, outcomes


def by_width(outcomes: Sequence[Outcome]) -> list[str]:
    """The errors of all cells by the width of the freezing zone."""
    lines = [
        "| zone (voxels) | cells | 1 of 10 below (%) | median error (%) | 9 of 10 below (%) | "
        "largest (%) |",
        "|---|---|---|---|---|---|",
    ]
    voxels = np.concatenate([outcome.voxels for outcome in outcomes])
    error = np.concatenate([outcome.error for outcome in outcomes])
    for low, high in (*pairwise(WIDTHS), (0.0, 1.0), (1.0, 4.0)):
        part = error[(voxels >= low) & (voxels < high)]
        if part.size:
            lines.append(
                f"| {low:g} to {high:g} | {part.size} | "
                f"{np.percentile(part, 10.0):+.3g} | {np.median(part):+.3g} | "
                f"{np.percentile(part, 90.0):+.3g} | {part.max():+.3g} |"
            )
    return lines


def cases(part: str) -> list[Case]:
    """The cases of one part."""
    if part == "all":
        return cases("set") + cases("test")
    if part == "step":
        end_k = LIQUIDUS_K - 80.0
        return [
            Case(
                f"plate, {share:.0%} in 0.1 K",
                plate(),
                {end_k: 1.0, end_k + 0.1: 1.0 - share, LIQUIDUS_K: 0.0},
            )
            for share in (0.01, 0.05, 0.1, 0.3, 0.5)
        ]
    if part == "fine":
        return [Case(f"plate, h 300, {k:g} K", plate(), straight(k)) for k in (10.0, 2.0)]
    if part == "set":
        return [
            Case(f"{name}, h {h:g}, {range_k:g} K", body(), straight(range_k), h)
            for name, body, h in (
                ("plate", plate, 300.0),
                ("plate", plate, 3000.0),
                ("cube", cube, 300.0),
            )
            for range_k in (100.0, 50.0, 25.0, 10.0, 2.0)
        ]
    # 40 % of the heat in the last 10 K, as a remainder that freezes late would give.
    late = {LIQUIDUS_K - 80.0: 1.0, LIQUIDUS_K - 70.0: 0.6, LIQUIDUS_K: 0.0}
    # Most heat near the liquidus and a long tail.
    early = {LIQUIDUS_K - 100.0: 1.0, LIQUIDUS_K - 60.0: 0.9, LIQUIDUS_K - 20.0: 0.6}
    early[LIQUIDUS_K] = 0.0
    found = [
        Case(f"{name}, {range_k:g} K", body(), straight(range_k))
        for name, body in (("joint", joint), ("plate at a chill", beside_a_chill))
        for range_k in (100.0, 40.0, 10.0)
    ]
    for name, body in (("joint", joint), ("cube", cube)):
        found += [Case(f"{name}, late heat", body(), late), Case(f"{name}, tail", body(), early)]
    return found


def main(arguments: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.partition("\n")[0])
    parser.add_argument("part", choices=("set", "test", "all", "step", "fine"))
    part = parser.parse_args(arguments).part
    print(
        "| case | voxels | last time (%) | local time, median (%) | largest (%) | least zone | "
        "median zone | cells below 4 (%) | grid warning | zone warning |\n" + "|---" * 10 + "|"
    )
    outcomes: list[Outcome] = []
    for case in cases(part):
        rows, found = compare(case, 4 * FINE if part == "fine" else FINE)
        outcomes += found
        print("\n".join(rows), flush=True)
    print("\nAll runs:\n")
    print("\n".join(by_width(outcomes)))
    for warned in (False, True):
        chosen = [outcome for outcome in outcomes if outcome.warned == warned]
        if chosen:
            print(f"\nRuns {'with' if warned else 'without'} a grid warning:\n")
            print("\n".join(by_width(chosen)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
