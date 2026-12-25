"""Measure whether volume over cooling area tells before a run how wrong its times will be.

Usage::

    uv run python tools/measure_voxel_size_advice.py                  # a quick look, minutes
    uv run python tools/measure_voxel_size_advice.py --full           # both sets, over an hour

Every casting is long (one cell with insulated ends), of rectangular walls in sand, with walls of
different thickness. It is solved on grids of 12, 6, 4 and 3 mm and compared with a reference from
two grids, 3 and 1.5 mm. The quick look takes one casting of each set, the grids of 12, 6 and 4 mm
and a reference from 4 and 2 mm.

The limits of :mod:`mrfoundry.workflow.voxel_size_advice` were fixed on the first set (``FIT``)
and then tried on the second (``HOLD_OUT``), which has other shapes and materials.

All materials are fictitious. The results are in ``docs/measurements/voxel-size-advice.md``.
"""

from __future__ import annotations

import argparse
import math
import random
import sys
from collections.abc import Iterable
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

import numpy as np
from numpy.typing import NDArray

from mrfoundry.core.materials import Layer, Material, ResolvedEntry, ResolvedMaterial
from mrfoundry.mesh import MaterialCategory, MaterialDomain, MaterialEntry, MaterialTable
from mrfoundry.solid import (
    Adiabatic,
    InstantFill,
    OuterConditions,
    RunSettings,
    Side,
    simulate_solidification,
)

type Array = NDArray[np.float64]
type Wall = tuple[int, int, int, int]
"""x0, y0, x1, y1 in mm; multiples of 12, so that every grid meets every face."""
type Casting = tuple[Wall, ...]

METAL, SAND = 1, 2
SOURCE = "fictitious"
GRIDS_MM = (12.0, 6.0, 4.0, 3.0)
REFERENCE_MM = (3.0, 1.5)
QUICK_GRIDS_MM = (12.0, 6.0, 4.0)
QUICK_REFERENCE_MM = (4.0, 2.0)
SAND_AROUND_MM = 48.0
MOLD_K = 300.0
END_TIME_S = 1.0e6
REFERENCE_DIVISOR = 2.0
"""Share of the step between the two reference grids that is still missing on the finer one. It
belongs to an error that falls with the power 1.6 of the voxel size, measured in issue #2409."""
MODULUS_LIMITS = (2.25, 3.0, 4.0, 5.0, 6.0)
ERROR_LIMITS = (0.1, 0.05)

# Steps, a block with a fin, two blocks joined by a neck.
WALLS: tuple[Casting, ...] = (
    (
        (0, 0, 84, 36),
        (84, 0, 168, 12),
    ),
    (
        (0, 0, 84, 60),
        (84, 0, 144, 36),
    ),
    (
        (0, 0, 72, 48),
        (72, 0, 180, 12),
    ),
    (
        (0, 0, 72, 60),
        (72, 0, 132, 12),
    ),
    (
        (0, 0, 96, 72),
        (96, 0, 192, 60),
    ),
    (
        (0, 0, 84, 84),
        (84, 36, 120, 48),
    ),
    (
        (0, 0, 60, 60),
        (60, 24, 132, 36),
    ),
    (
        (0, 0, 84, 84),
        (84, 36, 180, 48),
    ),
    (
        (0, 0, 36, 36),
        (36, 12, 120, 24),
    ),
    (
        (0, 0, 48, 48),
        (48, 12, 108, 36),
    ),
    (
        (0, 0, 60, 60),
        (60, 0, 132, 24),
        (132, 0, 192, 60),
    ),
    (
        (0, 0, 60, 60),
        (60, 0, 84, 24),
        (84, 0, 144, 60),
    ),
    (
        (0, 0, 36, 36),
        (36, 0, 108, 24),
        (108, 0, 144, 36),
    ),
    (
        (0, 0, 48, 48),
        (48, 0, 120, 12),
        (120, 0, 180, 60),
    ),
    (
        (0, 0, 60, 60),
        (60, 0, 108, 12),
        (108, 0, 156, 48),
    ),
)
# T, L, hollow box, plate with two ribs, three steps.
OTHER_WALLS: tuple[Casting, ...] = (
    (
        (0, 0, 108, 36),
        (36, 36, 60, 72),
    ),
    (
        (0, 0, 84, 36),
        (36, 36, 48, 108),
    ),
    (
        (0, 0, 72, 12),
        (24, 12, 48, 96),
    ),
    (
        (0, 0, 84, 12),
        (12, 12, 60, 96),
    ),
    (
        (0, 0, 84, 12),
        (0, 12, 12, 84),
    ),
    (
        (0, 0, 96, 12),
        (0, 12, 36, 60),
    ),
    (
        (0, 0, 120, 24),
        (0, 24, 24, 84),
    ),
    (
        (0, 0, 72, 24),
        (0, 24, 12, 72),
        (60, 24, 72, 72),
        (0, 72, 72, 108),
    ),
    (
        (0, 0, 96, 24),
        (0, 24, 24, 84),
        (84, 24, 96, 84),
        (0, 84, 96, 108),
    ),
    (
        (0, 0, 84, 24),
        (0, 24, 12, 60),
        (60, 24, 84, 60),
        (0, 60, 84, 72),
    ),
    (
        (0, 0, 108, 24),
        (0, 24, 12, 72),
        (84, 24, 108, 72),
        (0, 72, 108, 108),
    ),
    (
        (0, 0, 120, 48),
        (24, 48, 48, 96),
        (84, 48, 96, 108),
    ),
    (
        (0, 0, 132, 24),
        (24, 24, 48, 84),
        (84, 24, 108, 60),
    ),
    (
        (0, 0, 120, 36),
        (24, 36, 36, 60),
        (84, 36, 96, 96),
    ),
    (
        (0, 0, 48, 60),
        (48, 0, 96, 48),
        (96, 0, 144, 24),
    ),
    (
        (0, 0, 60, 48),
        (60, 0, 120, 24),
        (120, 0, 192, 12),
    ),
    (
        (0, 0, 72, 72),
        (72, 0, 132, 24),
        (132, 0, 204, 12),
    ),
)

# Plain bars: all of the metal is far from the sand, and nothing thin takes heat away.
BARS: tuple[Casting, ...] = (
    ((0, 0, 36, 36),),
    ((0, 0, 36, 48),),
    ((0, 0, 48, 60),),
    ((0, 0, 60, 84),),
)
RANDOM_CASES = 24
RANDOM_SEED = 2472


@dataclass(frozen=True)
class Case:
    """A fictitious alloy, sand and contact. Tables are by temperature in K."""

    metal_kg_per_m3: float
    metal_w_per_m_k: dict[float, float]
    metal_j_per_kg_k: dict[float, float]
    latent_heat_j_per_kg: float
    solidus_k: float
    liquidus_k: float
    pour_k: float
    sand_kg_per_m3: float
    sand_w_per_m_k: dict[float, float]
    sand_j_per_kg_k: dict[float, float]
    contact_w_per_m2_k: float


def _case_2409(contact_w_per_m2_k: float) -> Case:
    """The fictitious materials of issue #2409."""
    return Case(
        7000.0,
        {200.0: 45.0, 300.0: 45.0, 1700.0: 28.0, 1750.0: 25.0, 2100.0: 25.0},
        {200.0: 500.0, 300.0: 500.0, 1700.0: 800.0, 1750.0: 850.0, 2100.0: 850.0},
        250e3,
        1700.0,
        1750.0,
        1800.0,
        1600.0,
        {200.0: 0.8, 300.0: 0.8, 800.0: 0.6, 1800.0: 1.4, 2100.0: 1.4},
        {200.0: 800.0, 300.0: 800.0, 800.0: 1100.0, 1800.0: 1200.0, 2100.0: 1200.0},
        contact_w_per_m2_k,
    )


CASES: dict[str, Case] = {
    "contact 400": _case_2409(400.0),
    "contact 3000": _case_2409(3000.0),
    "perfect contact": _case_2409(1e6),
    "light metal": Case(
        2500.0,
        {200.0: 150.0, 2100.0: 150.0},
        {200.0: 1000.0, 2100.0: 1000.0},
        400e3,
        820.0,
        880.0,
        950.0,
        1600.0,
        {200.0: 0.7, 2100.0: 0.7},
        {200.0: 1000.0, 2100.0: 1000.0},
        1500.0,
    ),
    "wide freezing range": Case(
        7000.0,
        {200.0: 40.0, 2100.0: 30.0},
        {200.0: 600.0, 2100.0: 800.0},
        220e3,
        1450.0,
        1600.0,
        1650.0,
        1500.0,
        {200.0: 1.0, 2100.0: 1.0},
        {200.0: 1000.0, 2100.0: 1100.0},
        800.0,
    ),
    "heavy sand": Case(
        7000.0,
        {200.0: 35.0, 2100.0: 30.0},
        {200.0: 700.0, 2100.0: 800.0},
        260e3,
        1690.0,
        1730.0,
        1790.0,
        2600.0,
        {200.0: 1.2, 2100.0: 0.9},
        {200.0: 900.0, 2100.0: 1200.0},
        1000.0,
    ),
}
CASES["steep sand"] = replace(
    CASES["perfect contact"],
    sand_w_per_m_k={200.0: 0.5, 800.0: 0.5, 1800.0: 2.0, 2100.0: 2.0},
)


def random_jobs() -> list[tuple[Casting, Case]]:
    """Random bars, half of them with a fin, with random materials, contacts and sands."""
    draw = random.Random(RANDOM_SEED)
    found: list[tuple[Casting, Case]] = []
    for number in range(RANDOM_CASES):
        height = 12 * draw.randint(3, 6)
        width = 12 * draw.randint(3, 8)
        casting: Casting = ((0, 0, width, height),)
        if number % 2:
            low = 12 * draw.randint(0, height // 12 - 1)
            casting += ((width, low, width + 12 * draw.randint(1, 4), low + 12),)
        cool, middle = draw.uniform(0.4, 1.2), draw.uniform(0.4, 1.0)
        hot = middle * draw.uniform(1.0, 4.0)
        solidus_k = draw.uniform(1500.0, 1720.0)
        liquidus_k = solidus_k + draw.uniform(20.0, 150.0)
        case = replace(
            CASES["contact 3000"],
            metal_kg_per_m3=draw.uniform(2500.0, 7500.0),
            latent_heat_j_per_kg=draw.uniform(200e3, 400e3),
            solidus_k=solidus_k,
            liquidus_k=liquidus_k,
            pour_k=liquidus_k + draw.uniform(10.0, 100.0),
            sand_kg_per_m3=draw.uniform(1300.0, 2500.0),
            sand_w_per_m_k={200.0: cool, 300.0: cool, 800.0: middle, 1800.0: hot, 2100.0: hot},
            contact_w_per_m2_k=draw.choice([1000.0, 3000.0, 1e6]),
        )
        found.append((casting, case))
    return found


def jobs_of_sets() -> dict[str, list[tuple[Casting, Case]]]:
    """The castings and cases of every set, by its name."""
    old = ("contact 400", "contact 3000", "perfect contact")
    other = ("contact 3000", "light metal", "wide freezing range", "heavy sand")
    return {
        "walls": [(c, CASES[k]) for c in WALLS for k in old],
        "other walls": [(c, CASES[k]) for c in OTHER_WALLS for k in other],
        "bars": [(c, CASES[k]) for c in BARS for k in ("perfect contact", "steep sand")],
        "random": random_jobs(),
    }


def _material(name: str, values: dict[str, tuple[str, Any]], **fields: Any) -> ResolvedMaterial:
    scalars, tables = [], []
    for name_of_property, (unit, given) in values.items():
        entry: dict[str, Any] = {
            "property": name_of_property,
            "unit": unit,
            "description": "Fictitious.",
            "confidence": "low",
            "origin": "literature",
            "source": {"bibtex_key": SOURCE, "page": "1"},
        }
        if name_of_property == "density_solid_kg_per_m3":
            entry["at_temperature_k"] = MOLD_K
        if name_of_property == "solid_fraction":
            entry["basis"] = "mass"
        if isinstance(given, dict):
            tables.append({**entry, "temperature_k": list(given), "values": [*given.values()]})
        else:
            limits = {"min": 0.0, "max": math.inf, "unit": unit}
            scalars.append({**entry, "value": given, "valid_range": limits})
    model = Material.model_validate(
        {
            "id": name,
            "description": "Fictitious material for a measurement, not a real one.",
            "properties": scalars,
            "tables": tables,
            **fields,
        }
    )
    return ResolvedMaterial(
        model, {e.key: ResolvedEntry(e, Layer.PUBLIC, Path(f"{name}.toml")) for e in model.entries}
    )


def _thermal(density: float, w_per_m_k: Any, j_per_kg_k: Any) -> dict[str, tuple[str, Any]]:
    return {
        "density_solid_kg_per_m3": ("kg/m3", density),
        "thermal_conductivity_w_per_m_k": ("W/(m*K)", w_per_m_k),
        "specific_heat_j_per_kg_k": ("J/(kg*K)", j_per_kg_k),
    }


def _materials(case: Case) -> dict[str, ResolvedMaterial]:
    metal = _thermal(case.metal_kg_per_m3, case.metal_w_per_m_k, case.metal_j_per_kg_k)
    solid_fraction = {200.0: 1.0, case.solidus_k: 1.0, case.liquidus_k: 0.0, 2100.0: 0.0}
    metal |= {
        "latent_heat_j_per_kg": ("J/kg", case.latent_heat_j_per_kg),
        "solid_fraction": ("1", solid_fraction),
    }
    contact = {"heat_transfer_coefficient_w_per_m2_k": ("W/(m2*K)", case.contact_w_per_m2_k)}
    found = (
        _material("alloy", metal, kind="alloy", family="cast_steel", thermal_model="cp_latent"),
        _material(
            "sand",
            _thermal(case.sand_kg_per_m3, case.sand_w_per_m_k, case.sand_j_per_kg_k),
            kind="mold",
        ),
        _material("alloy_sand", contact, kind="interface", alloy_id="alloy", mold_id="sand"),
    )
    return {material.id: material for material in found}


def metal_cells(casting: Casting, cell_mm: float) -> tuple[NDArray[np.bool_], Array]:
    """The metal on a grid with sand around it, and the corner of the grid in mm."""
    walls = np.array(casting, dtype=np.float64)
    low = walls[:, :2].min(axis=0) - SAND_AROUND_MM
    counts = np.rint((walls[:, 2:].max(axis=0) + SAND_AROUND_MM - low) / cell_mm).astype(int)
    x, y = (low[axis] + (np.arange(counts[axis]) + 0.5) * cell_mm for axis in (0, 1))
    metal = np.zeros(tuple(counts), dtype=bool)
    for x0, y0, x1, y1 in casting:
        metal |= ((x > x0) & (x < x1))[:, None] & ((y > y0) & (y < y1))[None]
    return metal, low


def modulus_mm(casting: Casting) -> float:
    """Volume over cooling area. The faces lie on a grid of 12 mm, so the count is exact."""
    cell_mm = 12.0
    metal, _ = metal_cells(casting, cell_mm)
    faces = sum(np.count_nonzero(metal & ~np.roll(metal, s, a)) for a in (0, 1) for s in (1, -1))
    return float(np.count_nonzero(metal) / faces * cell_mm)


def freezing_times(casting: Casting, given: Case, cell_mm: float) -> Array:
    """The last solidification time, then the time in the middle of every wall, in s."""
    metal, low = metal_cells(casting, cell_mm)
    table = MaterialTable(
        (
            MaterialEntry(METAL, "alloy", MaterialCategory.CASTING),
            MaterialEntry(SAND, "sand", MaterialCategory.SAND),
        )
    )
    labels = np.where(metal, METAL, SAND).astype(np.uint8)[:, :, None]
    cell_m = cell_mm / 1000.0
    domain = MaterialDomain(labels, (0.0, 0.0, 0.0), (cell_m, cell_m, cell_m), table)
    run = simulate_solidification(
        domain,
        _materials(given),
        initial=InstantFill(given.pour_k, MOLD_K),
        settings=RunSettings(end_time_s=END_TIME_S, stop_when_solid=True),
        outer=OuterConditions({side: Adiabatic() for side in Side}),
    )
    field = run.solidification_time_s[:, :, 0]
    middles = (((x0 + x1) / 2.0, (y0 + y1) / 2.0) for x0, y0, x1, y1 in casting)
    points = [((x - low[0]) / cell_mm - 0.5, (y - low[1]) / cell_mm - 0.5) for x, y in middles]
    return np.array([np.nanmax(field), *(_between_cells(field, i, j) for i, j in points)])


def _between_cells(field: Array, i: float, j: float) -> float:
    """The value at a point between cell centers, linear along both axes."""
    i0, j0 = math.floor(i + 1e-9), math.floor(j + 1e-9)
    a, b = max(i - i0, 0.0), max(j - j0, 0.0)
    total = 0.0
    for di, dj, share in (
        (0, 0, (1 - a) * (1 - b)),
        (1, 0, a * (1 - b)),
        (0, 1, (1 - a) * b),
        (1, 1, a * b),
    ):
        if share > 1e-9:
            total += share * float(field[i0 + di, j0 + dj])
    return total


@dataclass(frozen=True)
class Row:
    """One casting and case on one grid. Errors are relative to the reference."""

    modulus_voxels: float
    half_walls_voxels: tuple[float, ...]
    last: float
    local: tuple[float, ...]
    reference_step: float
    """The last solidification time of the finer reference grid against the reference."""


def rows(casting: Casting, case: Case, full: bool = True) -> list[Row]:
    """The errors of one casting on every grid."""
    grids_mm = GRIDS_MM if full else QUICK_GRIDS_MM
    reference_mm = REFERENCE_MM if full else QUICK_REFERENCE_MM
    times = {mm: freezing_times(casting, case, mm) for mm in {*grids_mm, *reference_mm}}
    coarse, fine = (times[mm] for mm in reference_mm)
    reference = fine - (coarse - fine) / REFERENCE_DIVISOR
    found = []
    for mm in grids_mm:
        error = times[mm] / reference - 1.0
        found.append(
            Row(
                modulus_mm(casting) / mm,
                tuple(min(x1 - x0, y1 - y0) / 2.0 / mm for x0, y0, x1, y1 in casting),
                float(error[0]),
                tuple(float(e) for e in error[1:]),
                float((fine / reference - 1.0)[0]),
            )
        )
    return found


def report(name: str, found: list[Row]) -> Iterable[str]:
    """The tables of one set."""
    step = max(abs(row.reference_step) for row in found)
    yield f"{name}: {len(found)} runs; finest grid against the reference at most {step:.1%}"
    for limit in MODULUS_LIMITS:
        above = [row for row in found if row.modulus_voxels > limit]
        if above:
            last = [row.last for row in above]
            local = max(max(row.local) for row in above)
            yield (
                f"  modulus above {limit} voxels: {len(above)} runs, last time "
                f"{min(last):+.1%} to {max(last):+.1%}, worst wall {local:+.1%}"
            )
    last_errors = np.array([row.last for row in found])
    local_errors = np.array([e for row in found for e in row.local])
    measures = {
        "last time, modulus": (np.array([r.modulus_voxels for r in found]), last_errors),
        "last time, half the thinnest wall": (
            np.array([min(r.half_walls_voxels) for r in found]),
            last_errors,
        ),
        "walls, modulus": (
            np.array([r.modulus_voxels for r in found for _ in r.local]),
            local_errors,
        ),
        "walls, half of that wall": (
            np.array([w for r in found for w in r.half_walls_voxels]),
            local_errors,
        ),
    }
    for what, (voxels, errors) in measures.items():
        for limit in ERROR_LIMITS:
            bad = errors > limit
            if not bad.any():
                continue
            highest = voxels[bad].max()
            flagged = np.count_nonzero(~bad & (voxels <= highest))
            yield (
                f"  {what}: {np.count_nonzero(bad)} above {limit:.0%}, all at {highest:.2f} "
                f"voxels or less, with {flagged} of {np.count_nonzero(~bad)} others"
            )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Measure the advice on the voxel size.")
    parser.add_argument("--full", action="store_true", help="all sets, hours")
    full = parser.parse_args(argv).full
    with ProcessPoolExecutor() as pool:
        for name, jobs in jobs_of_sets().items():
            chosen = [(*job, full) for job in (jobs if full else jobs[:1])]
            found = [r for part in pool.map(rows, *zip(*chosen, strict=True)) for r in part]
            print("\n".join(report(name, found)), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
