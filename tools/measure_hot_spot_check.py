"""Measure how often the hot spots of the geometry are where the simulation freezes last.

Usage::

    uv run python tools/measure_hot_spot_check.py                # the table, about a minute
    uv run python tools/measure_hot_spot_check.py --cell-mm 2.5  # finer, about 20 minutes

Every case of :data:`SHAPES` is a casting of boxes in sand. Its hot spots
(:mod:`mrfoundry.analysis.hot_spots`) are compared with a run of the reference solver
(:mod:`mrfoundry.workflow.hot_spot_check`), for each sand of :data:`SANDS`.

All materials are fictitious. The results are in ``docs/measurements/hot-spot-check.md``.
"""

from __future__ import annotations

import argparse
import math
import os
from collections.abc import Sequence
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import Any

import numpy as np

from mrfoundry.analysis.edt_field import distance_field_m
from mrfoundry.analysis.hot_spots import find_hot_spots
from mrfoundry.core.materials import Layer, Material, ResolvedEntry, ResolvedMaterial
from mrfoundry.mesh import MaterialCategory, MaterialDomain, MaterialEntry, MaterialTable
from mrfoundry.solid import (
    Adiabatic,
    InstantFill,
    LiquidRegions,
    OuterConditions,
    RunSettings,
    Side,
    simulate_solidification,
)
from mrfoundry.workflow.hot_spot_check import HotSpotCheckResult, check_hot_spots

type Box = tuple[tuple[float, float, float], tuple[float, float, float]]
"""Lower and upper corner in millimeters."""

SHAPES: dict[str, tuple[list[Box], list[Box]]] = {
    "cube": ([((0, 0, 0), (60, 60, 60))], []),
    "plate": ([((0, 0, 0), (120, 120, 20))], []),
    "stepped plate": (
        [((0, 0, 0), (60, 60, 60)), ((60, 0, 0), (120, 60, 40)), ((120, 0, 0), (180, 60, 20))],
        [],
    ),
    "dumbbell": (
        [((0, 0, 0), (50, 50, 50)), ((50, 15, 15), (110, 35, 35)), ((110, 5, 5), (150, 45, 45))],
        [],
    ),
    "T junction": ([((0, 0, 0), (120, 60, 20)), ((50, 0, 20), (70, 60, 80))], []),
    "cube, weak chill": ([((0, 0, 0), (60, 60, 60))], [((-20, 0, 0), (0, 60, 60))]),
    "cube, strong chill": ([((0, 0, 0), (60, 60, 60))], [((-20, 0, 0), (0, 60, 60))]),
    "two cubes, 10 mm sand": ([((0, 0, 0), (50, 50, 50)), ((60, 0, 0), (110, 50, 50))], []),
    "two cubes, 50 mm sand": ([((0, 0, 0), (50, 50, 50)), ((100, 0, 0), (150, 50, 50))], []),
}
"""Boxes of metal and of chill."""

SAND_AROUND_MM = 30.0

# Fictitious materials: every number here is made up.
METAL, SAND, CHILL = 1, 2, 3
DENSITY_KG_PER_M3 = 1000.0
SPECIFIC_HEAT_J_PER_KG_K = 100.0
LATENT_HEAT_J_PER_KG = 50000.0
METAL_CONDUCTIVITY_W_PER_M_K = 10.0
CHILL_CONDUCTIVITY_W_PER_M_K = 50.0
CONTACT_W_PER_M2_K = 1000.0
STRONG_CHILL_CONTACT_W_PER_M2_K = 5000.0
"""Contact of the strong chill; the weak one has that of the sand."""
SANDS = {"conductive": 1.0, "insulating": 0.2}
"""Sand conductivity in W/(m*K): 10 and 50 times less than the metal."""
FREEZING = {700.0: 1.0, 800.0: 0.0}
POUR_K, MOLD_K, END_S = 900.0, 300.0, 20000.0
SOURCE = "fictitious"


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
            entry["at_temperature_k"] = 300.0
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


def _thermal(conductivity_w_per_m_k: float) -> dict[str, tuple[str, Any]]:
    return {
        "density_solid_kg_per_m3": ("kg/m3", DENSITY_KG_PER_M3),
        "thermal_conductivity_w_per_m_k": (
            "W/(m*K)",
            {200.0: conductivity_w_per_m_k, 1300.0: conductivity_w_per_m_k},
        ),
        "specific_heat_j_per_kg_k": (
            "J/(kg*K)",
            {200.0: SPECIFIC_HEAT_J_PER_KG_K, 1300.0: SPECIFIC_HEAT_J_PER_KG_K},
        ),
    }


def _materials(
    sand_w_per_m_k: float, chill_contact_w_per_m2_k: float
) -> dict[str, ResolvedMaterial]:
    latent = {
        "latent_heat_j_per_kg": ("J/kg", LATENT_HEAT_J_PER_KG),
        "solid_fraction": ("1", {200.0: 1.0, **FREEZING, 1300.0: 0.0}),
    }
    found = [
        _material(
            "alloy",
            _thermal(METAL_CONDUCTIVITY_W_PER_M_K) | latent,
            kind="alloy",
            family="cast_steel",
            thermal_model="cp_latent",
        ),
        _material("sand", _thermal(sand_w_per_m_k), kind="mold"),
        _material("chill", _thermal(CHILL_CONDUCTIVITY_W_PER_M_K), kind="mold"),
        *(
            _material(
                f"alloy_{mold}",
                {"heat_transfer_coefficient_w_per_m2_k": ("W/(m2*K)", contact)},
                kind="interface",
                alloy_id="alloy",
                mold_id=mold,
            )
            for mold, contact in (
                ("sand", CONTACT_W_PER_M2_K),
                ("chill", chill_contact_w_per_m2_k),
            )
        ),
    ]
    return {material.id: material for material in found}


def _domain(shape: str, cell_mm: float) -> MaterialDomain:
    metal, chill = SHAPES[shape]
    corners = np.array(metal + chill, dtype=np.float64)
    low = corners[:, 0].min(axis=0) - SAND_AROUND_MM
    high = corners[:, 1].max(axis=0) + SAND_AROUND_MM
    counts = np.round((high - low) / cell_mm).astype(int)
    ids = np.full(counts, SAND, dtype=np.uint8)
    for boxes, material_id in ((chill, CHILL), (metal, METAL)):
        for box in boxes:
            first, last = (np.round((np.array(c) - low) / cell_mm).astype(int) for c in box)
            ids[tuple(slice(a, b) for a, b in zip(first, last, strict=True))] = material_id
    entries = [
        MaterialEntry(METAL, "alloy", MaterialCategory.CASTING),
        MaterialEntry(SAND, "sand", MaterialCategory.SAND),
    ]
    if chill:
        entries.append(MaterialEntry(CHILL, "chill", MaterialCategory.CHILL))
    x, y, z = (float(v) / 1000.0 for v in low)
    return MaterialDomain(ids, (x, y, z), (cell_mm / 1000.0,) * 3, MaterialTable(tuple(entries)))


def measure(shape: str, sand: str, cell_mm: float) -> HotSpotCheckResult:
    """Compare both methods on one case."""
    domain = _domain(shape, cell_mm)
    strong = shape == "cube, strong chill"
    faces = LiquidRegions()
    corners = LiquidRegions(connectivity=26, name="liquid_regions_26")
    run = simulate_solidification(
        domain,
        _materials(SANDS[sand], STRONG_CHILL_CONTACT_W_PER_M2_K if strong else CONTACT_W_PER_M2_K),
        initial=InstantFill(POUR_K, MOLD_K),
        settings=RunSettings(end_time_s=END_S, stop_when_solid=True),
        outer=OuterConditions({side: Adiabatic() for side in Side}),
        observers=[faces, corners],
    )
    hot_spots = find_hot_spots(distance_field_m(domain.voxel_grid(MaterialCategory.CASTING)))
    return check_hot_spots(hot_spots, run, [faces.result, corners.result])


def _row(shape: str, sand: str, found: HotSpotCheckResult) -> str:
    check = found.checks[0]
    shares = [
        (left.nearest_distance_m or 0.0) / left.inscribed_radius_m
        for left in check.unmatched_hot_spots
    ] + [pair.distance_m / pair.inscribed_radius_m for pair in check.pairs]
    seen = {c.value for left in check.unmatched_hot_spots for c in left.circumstances}
    seen |= {c.value for left in check.unmatched_regions for c in left.circumstances}
    spots = len(check.pairs) + len(check.unmatched_hot_spots)
    cells = [
        shape,
        sand,
        f"{len(check.pairs)} of {spots}",
        str(len(check.unmatched_regions)),
        " / ".join(f"{share:.2f}" for share in sorted(shares)),
        " / ".join(str(other.pairs) for other in check.sensitivity),
        str(len(check.order_conflicts)),
        "yes" if found.connectivity_matters else "no",
        ", ".join(sorted(seen)) or "-",
    ]
    return "| " + " | ".join(cells) + " |"


def table(cell_mm: float) -> list[str]:
    """All cases as a Markdown table."""
    cases = [(shape, sand) for shape in SHAPES for sand in SANDS]
    with ProcessPoolExecutor(os.cpu_count()) as pool:
        jobs = [pool.submit(measure, shape, sand, cell_mm) for shape, sand in cases]
        found = [job.result() for job in jobs]
    checks = [result.checks[0] for result in found]
    pairs = sum(len(check.pairs) for check in checks)
    spots = pairs + sum(len(check.unmatched_hot_spots) for check in checks)
    return [
        "| case | sand | hot spots with a region | regions left | distance / R "
        "| pairs at 0.5 / 1 / 2 x tolerance | order conflicts | 6 and 26 differ | found there |",
        "|---|---|---|---|---|---|---|---|---|",
        *(_row(*case, result) for case, result in zip(cases, found, strict=True)),
        "",
        f"{pairs} of {spots} hot spots have a region; "
        f"{sum(check.agrees for check in checks)} of {len(cases)} cases agree completely.",
    ]


def main(arguments: Sequence[str] | None = None) -> None:
    """Print the table."""
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    parser.add_argument("--cell-mm", type=float, default=5.0, help="cell size, a divisor of 5")
    print("\n".join(table(parser.parse_args(arguments).cell_mm)))


if __name__ == "__main__":
    main()
