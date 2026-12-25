"""Outside review of ``implicit_step.py`` against the explicit native step.

Usage::

    uv run python tools/solid_speed/outside_review.py CASE VOXEL_MM KIND OUT.npz
    uv run python tools/solid_speed/outside_review.py compare OUT_EXPLICIT.npz OUT_OTHER.npz ...

``KIND`` is ``explicit``, ``half`` (explicit, half its usual step) or ``implicit``. The cases and
what counts as a failure are in ``reports/review-outside.md``. All materials are fictitious.
"""

from __future__ import annotations

import importlib
import json
import math
import sys
import time
from pathlib import Path
from typing import Any

import numpy as np
from numpy.typing import NDArray

from mrfoundry.mesh import MaterialCategory, MaterialDomain, MaterialEntry, MaterialTable
from mrfoundry.solid import (
    ConductionProblem,
    Convection,
    EvaluationSolidFraction,
    EvaluationTemperature,
    InstantFill,
    LiquidRegions,
    NativeUpdateStep,
    Niyama,
    OuterConditions,
    RunSettings,
    Side,
    ThermalState,
    simulate_solidification,
)
from mrfoundry.solid.local_time_check import FREEZING_ZONE_QUANTITY

sys.path[:0] = [str(Path(__file__).parent), str(Path(__file__).parents[1])]

implicit = importlib.import_module("implicit_step")
study = importlib.import_module("local_time_study")

type Array = NDArray[np.float64]

METAL, SAND, CHILL = study.METAL, study.SAND, study.CHILL
# number: freezing range in K, chill, contact with sand
CASES = {
    1: (0.0, False, 300.0),
    2: (0.0, True, 300.0),
    3: (2.0, False, 300.0),
    4: (2.0, True, 300.0),
    5: (50.0, False, 300.0),
    6: (50.0, True, 300.0),
    7: (50.0, False, 5000.0),
}
FROZEN = implicit.Method(share=0.05, ending=0.01, first_step_s=0.05, first_of_limit=0.25)


def domain(chill: bool, voxel_mm: float) -> MaterialDomain:
    """A block with a fin on its high x side, and the chill on its low x side."""

    def n(length_mm: float) -> int:
        count = round(length_mm / voxel_mm)
        assert math.isclose(count * voxel_mm, length_mm)
        return count

    sand, block, fin, thick = n(25.0), n(40.0), n(40.0), n(20.0)
    ids = np.full((2 * sand + thick + block + fin, block + 2 * sand, block + 2 * sand), SAND)
    x, middle = sand + thick, slice(sand, sand + block)
    ids[x : x + block, middle, middle] = METAL
    low = sand + n(15.0)
    ids[x + block : x + block + fin, low : low + n(7.5), middle] = METAL
    if chill:
        ids[sand:x, middle, middle] = CHILL
    entries = [
        MaterialEntry(METAL, "fictitious_alloy", MaterialCategory.CASTING),
        MaterialEntry(SAND, "fictitious_sand", MaterialCategory.SAND),
    ]
    if chill:
        entries.append(MaterialEntry(CHILL, "fictitious_chill", MaterialCategory.CHILL))
    return MaterialDomain(
        ids.astype(np.uint8), (0.0, 0.0, 0.0), (voxel_mm / 1e3,) * 3, MaterialTable(tuple(entries))
    )


def materials(range_k: float, chill: bool, contact: float) -> dict[str, Any]:
    """Those of ``local_time_study.py``, with a copper-like chill."""
    case = study.Case("", np.zeros(1, dtype=np.uint8), study.straight(range_k or 1.0), contact)
    made: dict[str, Any] = study._materials(case)
    if range_k == 0.0:
        entries = study._thermal(
            7000.0,
            {300.0: 500.0, 1700.0: 800.0, 1750.0: 850.0, 1800.0: 850.0},
            {300.0: 45.0, 1700.0: 28.0, 1750.0: 25.0, 1800.0: 25.0},
        )
        entries += [
            study._scalar("latent_heat_j_per_kg", "J/kg", 250e3),
            study._scalar("melting_temperature_k", "K", study.LIQUIDUS_K),
        ]
        made["fictitious_alloy"] = study._material(
            "fictitious_alloy",
            entries,
            kind="alloy",
            family="cast_steel",
            thermal_model="cp_latent",
        )
    if chill:
        made["fictitious_chill"] = study._material(
            "fictitious_chill",
            study._thermal(8900.0, {300.0: 385.0, 1800.0: 480.0}, {300.0: 390.0, 1800.0: 330.0}),
            kind="mold",
        )
        made["fictitious_alloy_on_chill"] = study._material(
            "fictitious_alloy_on_chill",
            [study._scalar("heat_transfer_coefficient_w_per_m2_k", "W/(m2*K)", 5000.0)],
            kind="interface",
            alloy_id="fictitious_alloy",
            mold_id="fictitious_chill",
        )
    else:
        del made["fictitious_chill"], made["fictitious_alloy_on_chill"]
    return made


class Watch:
    """An update step that hands on to another one and does its own accounts of every step."""

    def __init__(self, problem: ConductionProblem, inner: Any) -> None:
        self.inner, self.name, self.problem = inner, inner.name, problem
        self.ids = problem.material_ids.reshape(-1).astype(np.intp)
        self.metal = np.flatnonzero(self.ids == METAL)
        table = problem.enthalpy_tables[METAL]
        assert table.fully_solid_enthalpy_j_per_m3 is not None
        assert table.fully_liquid_enthalpy_j_per_m3 is not None
        self.solid = float(table.fully_solid_enthalpy_j_per_m3)
        self.liquid = float(table.fully_liquid_enthalpy_j_per_m3)
        self.at_s, self.number = 0.0, 0
        self.rows: list[list[float]] = []
        self.reported_j = self.mine_j = 0.0
        self.liquid_step = np.full(self.metal.size, -1)
        self.solid_step = np.full(self.metal.size, -1)
        self.solid_before = np.zeros(self.metal.size, dtype=np.bool_)
        self.remelted = np.zeros(self.metal.size, dtype=np.bool_)
        self.above = {limit: 0 for limit in (0.001, 0.01, 0.1, 1.0)}
        self.worst_k, self.worst_at = 0.0, (0.0, 0, 0.0)
        self.metal_steps_above = 0
        self.first: Array | None = None
        self.last_flux_w = 0.0

    def heat_j(self, state: ThermalState) -> Array:
        """Heat in the metal, the sand and the chill."""
        flat = state.enthalpy_j_per_m3.reshape(-1)
        return np.array(
            [math.fsum(flat[self.ids == number]) for number in (METAL, SAND, CHILL)]
        ) * (self.problem.cell_volume_m3)

    def flux_w(self, state: ThermalState) -> float:
        """Heat that comes in through the outer faces, from the temperatures alone."""
        flat, total = state.temperature_k.reshape(-1), 0.0
        for faces in self.problem.outer_faces:
            t = flat[faces.cells]
            width_m = self.problem.spacing_m[faces.axis]
            area_m2 = self.problem.cell_volume_m3 / width_m
            for number in np.unique(self.ids[faces.cells]):
                here = self.ids[faces.cells] == number
                curve = self.problem.conductivity_tables[int(number)]
                k = np.interp(t[here], curve.temperature_k, curve.conductivity_w_per_m_k)
                r = faces.resistance_m2_k_per_w + 0.5 * width_m / k
                total += area_m2 * float(np.sum((faces.temperature_k - t[here]) / r))
        return total

    def advance(self, old: ThermalState, new: ThermalState, time_step_s: float) -> float:
        if self.first is None:
            self.first = self.heat_j(old)
            self.last_flux_w = self.flux_w(old)
        outer_j = float(self.inner.advance(old, new, time_step_s))
        self.number += 1
        self.at_s += time_step_s
        self.reported_j += outer_j
        flux_w = self.flux_w(new)
        self.mine_j += 0.5 * time_step_s * (self.last_flux_w + flux_w)
        self.last_flux_w = flux_w
        change = self.heat_j(new) - self.first
        self.rows.append([self.at_s, *change, self.reported_j, self.mine_j])

        now = new.enthalpy_j_per_m3.reshape(-1)[self.metal]
        self.liquid_step[(self.liquid_step < 0) & (now < self.liquid)] = self.number
        solid = now <= self.solid
        self.remelted |= self.solid_before & ~solid
        self.solid_step[solid & (self.solid_step < 0)] = self.number
        self.solid_before = solid

        # A cell may not end warmer than itself before and all its neighbors before and after.
        t, before = new.temperature_k, old.temperature_k
        both = np.maximum(t, before)
        highest = before.copy()
        for axis in range(3):
            low = [slice(None)] * 3
            high = [slice(None)] * 3
            low[axis], high[axis] = slice(None, -1), slice(1, None)
            np.maximum(highest[tuple(low)], both[tuple(high)], out=highest[tuple(low)])
            np.maximum(highest[tuple(high)], both[tuple(low)], out=highest[tuple(high)])
        excess = (t - highest).reshape(-1)
        for limit in self.above:
            self.above[limit] += int(np.count_nonzero(excess > limit))
        self.metal_steps_above += int(np.count_nonzero(excess[self.metal] > 0.1))
        worst = int(np.argmax(excess))
        if excess[worst] > self.worst_k:
            self.worst_k = float(excess[worst])
            self.worst_at = (self.at_s, int(self.ids[worst]), time_step_s)
        return outer_j


def run(number: int, voxel_mm: float, kind: str, target: Path) -> None:
    range_k, chill, contact = CASES[number]
    made: list[Watch] = []

    def factory(problem: ConductionProblem) -> Watch:
        inner = (
            implicit.ImplicitStep(problem, FROZEN)
            if kind == "implicit"
            else NativeUpdateStep(problem)
        )
        made.append(Watch(problem, inner))
        return made[-1]

    note = "TODO(source): a numerical study, no criterion"
    point = (
        EvaluationSolidFraction(0.5, note)
        if range_k
        else EvaluationTemperature(study.LIQUIDUS_K - 5.0, note)
    )
    niyama, regions = Niyama(point), LiquidRegions(every_steps=1)
    air = Convection(20.0, 300.0, "TODO(source): fictitious")
    given: dict[str, Any] = {"safety_factor": 0.25} if kind == "half" else {}
    start = time.perf_counter()

    def simulate() -> Any:
        return simulate_solidification(
            domain(chill, voxel_mm),
            materials(range_k, chill, contact),
            initial=InstantFill(study.POUR_K, study.MOLD_K),
            settings=RunSettings(1e4, stop_when_solid=True, **given),
            outer=OuterConditions(dict.fromkeys(Side, air)),
            observers=[niyama, regions],
            update_step=factory,
        )

    if kind == "implicit":
        with implicit.growing_steps(FROZEN):
            result = simulate()
    else:
        result = simulate()
    watch = made[0]
    metal = watch.metal
    isolated = importlib.import_module("outcome").isolated_regions(regions.result)
    zone = [w for w in result.warnings if w.quantity == FREEZING_ZONE_QUANTITY]
    np.savez_compressed(
        target,
        solid_s=result.solidification_time_s.reshape(-1)[metal],
        liquid_s=result.liquidus_time_s.reshape(-1)[metal],
        niyama=niyama.result.niyama_sqrt_k_sqrt_s_per_m.reshape(-1)[metal],
        gradient=niyama.result.gradient_k_per_m.reshape(-1)[metal],
        rows=np.array(watch.rows),
        steps_inside=watch.solid_step - watch.liquid_step,
        fin=np.unravel_index(metal, result.domain.shape)[0]
        >= round((25.0 + 20.0 + 40.0) / voxel_mm),
        text=json.dumps(
            {
                "case": number,
                "voxel_mm": voxel_mm,
                "kind": kind,
                "wall_s": time.perf_counter() - start,
                "steps": watch.number,
                "cells": watch.ids.size,
                "above": watch.above,
                "metal_above_0.1": watch.metal_steps_above,
                "worst_k": watch.worst_k,
                "worst_at": watch.worst_at,
                "remelted_mine": int(watch.remelted.sum()),
                "remelted": result.remelted_cells,
                "isolated": isolated,
                "zone": [w.message[:90] for w in zone],
                "zone_least": [w.value for w in zone],
                "warnings": sorted(w.quantity for w in result.warnings),
                "retries": getattr(watch.inner, "retries", None),
                "residual_k": getattr(watch.inner, "worst_residual_k", None),
            },
            default=float,
        ),
    )


def compare(paths: list[Path]) -> None:
    """The numbers of the criteria for each file against the first one."""
    with np.load(paths[0]) as data:
        base = dict(data)
    for path in paths[1:]:
        with np.load(path) as data:
            mine = dict(data)
        text, other = (json.loads(str(d["text"])) for d in (mine, base))
        print(f"\n## case {text['case']}, {text['voxel_mm']} mm, {text['kind']}")
        print({k: (text[k], other[k]) for k in ("steps", "wall_s", "remelted", "remelted_mine")})
        last = [float(d["solid_s"].max()) for d in (mine, base)]
        print(f"1 last: {100 * (last[0] / last[1] - 1):+.3f} % of {last[1]:.2f} s")

        def show(name: str, a: Array, b: Array, where: Any = slice(None)) -> None:
            a, b = a[where], b[where]
            ok = np.isfinite(a) & np.isfinite(b) & (b != 0)
            if not ok.any():
                print(f"  {name}: none")
                return
            e = 100 * (a[ok] / b[ok] - 1)
            q = np.quantile(np.abs(e), [0.5, 0.9, 0.99, 1.0])
            print(
                f"  {name}: mean {e.mean():+.3f}, |median| {q[0]:.3f}, p90 {q[1]:.3f}, "
                f"p99 {q[2]:.3f}, max {q[3]:.3f} % of {ok.sum()}; "
                f"only one has it: {np.count_nonzero(np.isfinite(a) != np.isfinite(b))}"
            )

        show("solid", mine["solid_s"], base["solid_s"])
        show("liquidus", mine["liquid_s"], base["liquid_s"])
        local = [d["solid_s"] - d["liquid_s"] for d in (mine, base)]
        show("local", *local)
        show("local, fin", local[0], local[1], where=base["fin"])
        show("Niyama", mine["niyama"], base["niyama"])
        print("  isolated", [[round(v, 2) for v in r[:2]] for r in text["isolated"]])
        print("  isolated, first", [[round(v, 2) for v in r[:2]] for r in other["isolated"]])
        for name, d in (("this", mine), ("first", base)):
            rows = d["rows"]
            lost = -rows[:, 1]
            total = rows[:, 1:4].sum(axis=1)
            print(
                f"2 {name}: open balance max {np.max(np.abs(total - rows[:, 4]) / lost):.1e} of "
                f"the heat lost so far; outer heat {rows[-1, 4]:.0f} J, by my fluxes "
                f"{100 * (rows[-1, 5] / rows[-1, 4] - 1):+.3f} %"
            )
        full = -base["rows"][-1, 1]
        until = min(mine["rows"][-1, 0], base["rows"][-1, 0])
        at = np.geomspace(max(mine["rows"][0, 0], base["rows"][0, 0]), until, 4000)
        for i, name in ((1, "metal"), (2, "sand"), (3, "chill")):
            a, b = (np.interp(at, d["rows"][:, 0], d["rows"][:, i]) for d in (mine, base))
            j = int(np.argmax(np.abs(a - b)))
            print(
                f"  {name}: worst {100 * (a[j] - b[j]) / full:+.3f} % of the heat at {at[j]:.2f} s"
            )
        quick = mine["steps_inside"] <= 2
        print(f"3 within two steps: {quick.sum()} of {quick.size} metal cells")
        show("local, quick", local[0], local[1], where=quick)
        show("Niyama, quick", mine["niyama"], base["niyama"], where=quick)
        for t in (text, other):
            count = t["steps"] * t["cells"]
            print(
                f"4 {t['kind']}: above 0.001/0.01/0.1/1 K: {list(t['above'].values())} of "
                f"{count:.2e}, metal above 0.1: {t['metal_above_0.1']}, worst {t['worst_k']:.4f} K "
                f"at (s, material, step) {t['worst_at']}"
            )
            print(f"5 {t['kind']}: {t['zone']} least {t['zone_least']}")
        print("  retries, residual", text["retries"], text["residual_k"])
        print("  other warnings differ:", set(text["warnings"]) ^ set(other["warnings"]))


if __name__ == "__main__":
    if sys.argv[1] == "compare":
        compare([Path(name) for name in sys.argv[2:]])
    else:
        run(int(sys.argv[1]), float(sys.argv[2]), sys.argv[3], Path(sys.argv[4]))
