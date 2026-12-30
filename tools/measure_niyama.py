"""Measure how accurate the Niyama value of the reference solver is.

Usage::

    uv run python tools/measure_niyama.py              # both parts, about a minute
    uv run python tools/measure_niyama.py flat
    uv run python tools/measure_niyama.py cylinder

``flat`` cools a half-infinite casting from one face held at a temperature. Its temperature
depends on ``z = x / sqrt(t)`` alone, so the exact Niyama value follows from an ordinary
differential equation. It is the same at every depth. The error of every cell is given with the
ratio ``cell_step_over_freezing_width`` of :mod:`mrfoundry.solid.niyama`, and by case, there with
the cells of ``mixed_rate`` apart. A face just below the end of freezing gives the small
gradients of a sand mold.

``cylinder`` freezes a long cylinder in sand, whose wall is a staircase on the grid. All cells at
one distance from the axis should have one value. The tool gives how far each cell is from the mean
of its ring, one cell wide, by ``surface_layer``, without and with the factors of the contact area
(:mod:`mrfoundry.mesh.contact_area`).

All materials are fictitious. The results are in ``docs/measurements/niyama.md``.
"""

from __future__ import annotations

import argparse
import itertools
import math
import sys
from collections.abc import Iterable
from dataclasses import replace
from pathlib import Path
from typing import Any

import numpy as np
from numpy.typing import NDArray
from scipy.integrate import solve_ivp

from mrfoundry.core.materials import Layer, Material, ResolvedEntry, ResolvedMaterial
from mrfoundry.geometry import t0
from mrfoundry.mesh import (
    DomainBody,
    GeneratedMaterialDomain,
    MaterialCategory,
    MaterialDomain,
    MaterialEntry,
    MaterialTable,
    generate_material_domain,
    generate_voxel_grid,
)
from mrfoundry.solid import (
    Adiabatic,
    EvaluationSolidFraction,
    InstantFill,
    Niyama,
    NiyamaResult,
    OuterCondition,
    OuterConditions,
    PrescribedTemperature,
    RunSettings,
    Side,
    simulate_solidification,
)
from mrfoundry.solid.niyama import MAX_CELL_STEP_OVER_FREEZING_WIDTH

type Array = NDArray[np.float64]
type FlatCase = tuple[dict[float, float], float] | tuple[dict[float, float], float, float, float]

# Fictitious materials: every number here is made up.
METAL = 1
DENSITY_KG_PER_M3 = 1000.0
SPECIFIC_HEAT_J_PER_KG_K = 100.0
LATENT_HEAT_J_PER_KG = 50000.0
METAL_CONDUCTIVITY_W_PER_M_K = 10.0
SAND_CONDUCTIVITY_W_PER_M_K = 1.0
CONTACT_W_PER_M2_K = 1000.0
LIQUIDUS_K = 800.0
POUR_K, FACE_K = 1000.0, 400.0
LOW_POUR_K = 805.0
SOURCE = "fictitious"

CELL_M = 0.005
LINEAR_CASES = tuple(
    ({LIQUIDUS_K - range_k: 1.0, LIQUIDUS_K: 0.0}, at)
    for range_k in (200.0, 100.0, 50.0, 20.0, 5.0)
    for at in (0.5, 0.9)
)
"""Solid fraction by temperature and the solid fraction of the evaluation point. The cell width is
no parameter: length and time scale out of this problem, so every cell width gives the same."""
STEEP_CASES = (
    ({700.0: 1.0, 702.0: 0.6, 800.0: 0.0}, 0.9),
    ({600.0: 1.0, 602.0: 0.5, 800.0: 0.0}, 0.9),
    ({700.0: 1.0, 710.0: 0.8, 800.0: 0.0}, 0.9),
    ({600.0: 1.0, 780.0: 0.95, 800.0: 0.0}, 0.5),
    ({600.0: 1.0, 780.0: 0.95, 800.0: 0.0}, 0.98),
    ({600.0: 1.0, 700.0: 0.7, 800.0: 0.0}, 0.9),
    ({600.0: 1.0, 700.0: 0.3, 800.0: 0.0}, 0.5),
)
"""The same for alloys that release much of their heat in a small part of the range."""
CORNER_CASES = (
    *(({800.0 - range_k: 1.0, 800.0: 0.0}, 1.0) for range_k in (200.0, 100.0, 50.0)),
    *(({600.0: 1.0, 700.0: 0.95, 800.0: 0.0}, at) for at in (0.95, 0.951, 0.955, 0.96, 0.97)),
    *(({600.0: 1.0, 700.0: 0.8, 800.0: 0.0}, at) for at in (0.8, 0.82, 0.85)),
    ({600.0: 1.0, 700.0: 0.6, 800.0: 0.0}, 0.6),
    ({600.0: 1.0, 700.0: 0.4, 800.0: 0.0}, 0.4),
    ({600.0: 1.0, 700.0: 0.3, 800.0: 0.0}, 0.3),
    ({600.0: 1.0, 620.0: 0.8, 800.0: 0.0}, 0.8),
    ({700.0: 1.0, 710.0: 0.6, 800.0: 0.0}, 0.6),
)
"""At or just below a corner of the curve, or at the end of freezing, where the cooling rate mixes
two parts of the curve."""
OTHER_CONDITIONS = tuple(
    (freezing, at, face_k, pour_k)
    for freezing, at in (
        ({750.0: 1.0, 800.0: 0.0}, 0.1),
        ({700.0: 1.0, 800.0: 0.0}, 0.1),
        ({700.0: 1.0, 800.0: 0.0}, 0.5),
        ({700.0: 1.0, 800.0: 0.0}, 0.9),
        ({700.0: 1.0, 710.0: 0.8, 800.0: 0.0}, 0.9),
        ({600.0: 1.0, 700.0: 0.95, 800.0: 0.0}, 0.96),
    )
    for face_k, pour_k in ((400.0, LOW_POUR_K), (min(freezing) - 10.0, POUR_K))
)
"""The same with little superheat, and with a face just below the end of freezing."""
FLAT_DEPTH_M, FLAT_END_S = 0.24, 80.0
RATIO_BINS = (0.0, 0.25, 0.5, 0.75, 1.0, 2.0, 4.0, 10.0, math.inf)

CYLINDER_RADIUS_M, SAND_M = 0.04, 0.03
CYLINDER_CASES = (8, 16)
"""Cells along the radius."""
CYLINDER_POUR_K, CYLINDER_END_S = 850.0, 4000.0
CYLINDER_FREEZING = {700.0: 1.0, 800.0: 0.0}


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


def _materials(freezing: dict[float, float]) -> dict[str, ResolvedMaterial]:
    metal = _material(
        "fictitious_alloy",
        _thermal(METAL_CONDUCTIVITY_W_PER_M_K)
        | {
            "latent_heat_j_per_kg": ("J/kg", LATENT_HEAT_J_PER_KG),
            "solid_fraction": ("1", {200.0: 1.0, **freezing, 1300.0: 0.0}),
        },
        kind="alloy",
        family="cast_steel",
        thermal_model="cp_latent",
    )
    sand = _material("fictitious_sand", _thermal(SAND_CONDUCTIVITY_W_PER_M_K), kind="mold")
    contact = _material(
        "fictitious_contact",
        {"heat_transfer_coefficient_w_per_m2_k": ("W/(m2*K)", CONTACT_W_PER_M2_K)},
        kind="interface",
        alloy_id="fictitious_alloy",
        mold_id="fictitious_sand",
    )
    return {m.id: m for m in (metal, sand, contact)}


def _flat_domain() -> MaterialDomain:
    table = MaterialTable((MaterialEntry(METAL, "fictitious_alloy", MaterialCategory.CASTING),))
    ids = np.full((round(FLAT_DEPTH_M / CELL_M), 2, 2), METAL, dtype=np.uint8)
    return MaterialDomain(ids, (0.0, 0.0, 0.0), (CELL_M, CELL_M, CELL_M), table)


def _run(
    domain: MaterialDomain | GeneratedMaterialDomain,
    freezing: dict[float, float],
    at_solid_fraction: float,
    pour_k: float,
    held_k: dict[Side, float],
    end_s: float,
) -> NiyamaResult:
    sides: dict[Side, OuterCondition] = {side: Adiabatic() for side in Side}
    sides |= {side: PrescribedTemperature(value) for side, value in held_k.items()}
    observer = Niyama(EvaluationSolidFraction(at_solid_fraction, SOURCE))
    simulate_solidification(
        domain,
        _materials(freezing),
        initial=InstantFill(pour_k, 300.0),
        settings=RunSettings(end_time_s=end_s, stop_when_solid=True),
        outer=OuterConditions(sides),
        observers=[observer],
    )
    return observer.result


def exact_flat_value(
    freezing: dict[float, float],
    at_solid_fraction: float,
    face_k: float = FACE_K,
    pour_k: float = POUR_K,
) -> float:
    """The exact Niyama value of ``flat`` in K^0.5*s^0.5/m.

    With ``z = x / sqrt(t)`` the heat equation ``C dT/dt = k d2T/dx2`` becomes
    ``T'' = -z C / (2 k) T'``, and ``G = T' / sqrt(t)`` with ``-dT/dt = T' z / (2 t)`` gives
    ``Ny = sqrt(2 T' / z)``. ``C`` holds the latent heat of each part of the solid fraction curve.
    Integrated over the temperature: ``dz/dT = 1 / T'`` and ``dT'/dT = -z C / (2 k)``, so that
    every corner of the curve is the end of one integration.
    """
    points_k, fractions = list(freezing), list(freezing.values())
    at_k = float(np.interp(-at_solid_fraction, [-f for f in fractions], points_k))
    corners_k = sorted({face_k, at_k, *points_k, pour_k - 1e-3})  # the pouring temperature is far
    latent_j_per_m3 = DENSITY_KG_PER_M3 * LATENT_HEAT_J_PER_KG

    def shoot(slope: float) -> tuple[float, float]:
        """The slope left near the pouring temperature, or -1; and the value at the point."""
        state, value = [0.0, slope], math.nan
        for low_k, high_k in itertools.pairwise(corners_k):
            drop = np.interp(low_k, points_k, fractions) - np.interp(high_k, points_k, fractions)
            capacity = DENSITY_KG_PER_M3 * SPECIFIC_HEAT_J_PER_KG_K
            capacity += latent_j_per_m3 * float(drop) / (high_k - low_k)
            factor = capacity / (2.0 * METAL_CONDUCTIVITY_W_PER_M_K)

            def rates(_: float, y: Array, factor: float = factor) -> list[float]:
                return [1.0 / y[1], -factor * y[0]]

            def stops(_: float, y: Array) -> float:
                return float(y[1]) - 1e-3

            stops.terminal = True  # type: ignore[attr-defined]
            part = solve_ivp(rates, (low_k, high_k), state, rtol=1e-9, atol=1e-12, events=stops)
            if part.status != 0:
                return -1.0, value
            state = [float(part.y[0, -1]), float(part.y[1, -1])]
            if high_k == at_k:
                value = math.sqrt(2.0 * state[1] / state[0])
        return state[1], value

    low, high = 1e2, 1e7  # the smallest slope at the face that reaches the pouring temperature
    for _ in range(60):
        middle = math.sqrt(low * high)
        low, high = (low, middle) if shoot(middle)[0] > 0.0 else (middle, high)
    return shoot(high)[1]


def _span(errors: Array) -> str:
    if not errors.size:
        return "none"
    if errors.size == 1:
        return f"{errors[0]:+.0%}"
    return f"{errors.min():+.0%} to {errors.max():+.0%}"


def _flat_table(cases: Iterable[FlatCase], *, by_ratio: bool = True) -> list[str]:
    ratios, errors, by_case = [], [], []
    for freezing, at, *conditions in cases:
        face_k, pour_k = conditions or (FACE_K, POUR_K)
        result = _run(_flat_domain(), freezing, at, pour_k, {Side.X_MIN: face_k}, FLAT_END_S)
        value = result.niyama_sqrt_k_sqrt_s_per_m[:, 0, 0]
        known = np.isfinite(value)
        error = value[known] / exact_flat_value(freezing, at, face_k, pour_k) - 1.0
        ratio = result.cell_step_over_freezing_width[:, 0, 0][known]
        mixed = result.mixed_rate[:, 0, 0][known]
        inner = np.arange(error.size) > 0
        silent = inner & ~mixed & (ratio <= MAX_CELL_STEP_OVER_FREEZING_WIDTH)
        curve = ", ".join(f"{temperature:g} K: {f:g}" for temperature, f in freezing.items())
        by_case.append(
            f"| {curve} | {at:g} | {face_k:g} | {pour_k:g} | {result.freezing_width_k:.3g} | "
            f"{_span(error[silent])} | {_span(error[inner & mixed])} | {error[0]:+.0%} |"
        )
        ratios.append(ratio[inner])
        errors.append(error[inner])
    ratio, error = np.concatenate(ratios), np.concatenate(errors)
    lines = []
    if by_ratio:
        lines += ["| ratio | cells | lowest error | highest error |", "|---|---|---|---|"]
        for low, high in itertools.pairwise(RATIO_BINS):
            inside = error[(ratio > low) & (ratio <= high)]
            name = f"above {low:g}" if math.isinf(high) else f"{low:g} to {high:g}"
            if inside.size:
                lines.append(
                    f"| {name} | {inside.size} | {inside.min():+.0%} | {inside.max():+.0%} |"
                )
        lines.append("")
    lines += [
        "| solid fraction | point | face (K) | poured (K) | width (K) | no warning | mixed rate | "
        "outermost cell |",
        "|---|---|---|---|---|---|---|---|",
    ]
    return lines + by_case


def flat() -> list[str]:
    """Error by the ratio, without the cell at the cooled face, and by case."""
    return [
        "Solid fraction linear in temperature:",
        "",
        *_flat_table(LINEAR_CASES),
        "",
        "Much heat released in a small part of the range:",
        "",
        *_flat_table(STEEP_CASES),
        "",
        "Little superheat, or a face just below the end of freezing:",
        "",
        *_flat_table(OTHER_CONDITIONS, by_ratio=False),
        "",
        "At the end of freezing, and at or just below a corner of the curve:",
        "",
        *_flat_table(CORNER_CASES, by_ratio=False),
    ]


def _ring_deviations(domain: GeneratedMaterialDomain, cells: int) -> dict[int, Array]:
    """Deviation of the cells from the mean of their ring, for each surface layer."""
    result = _run(domain, CYLINDER_FREEZING, 0.9, CYLINDER_POUR_K, {}, CYLINDER_END_S)
    value = result.niyama_sqrt_k_sqrt_s_per_m[:, :, 0]
    layer = result.surface_layer[:, :, 0]
    center = np.arange(len(value)) + 0.5 - len(value) / 2
    radius = np.hypot(center[:, None], center[None, :])  # in cells
    # Near the axis the value itself changes within a ring: the gradient ends at zero there.
    known = np.isfinite(value) & (radius > cells / 3)
    deviation = np.full(value.shape, np.nan)
    ring = np.floor(cells - radius)
    for number in np.unique(ring[known]):
        inside = known & (ring == number)
        deviation[inside] = value[inside] / value[inside].mean() - 1.0
    return {number: deviation[known & (layer == number)] for number in (1, 2, 3, 4, 0)}


def cylinder() -> list[str]:
    """Deviation from the mean of the ring, by surface layer, without and with the factors."""
    lines = [
        "| cells in the radius | surface layer | cells | lowest | highest | std. deviation |",
        "|---|---|---|---|---|---|",
    ]
    for cells in CYLINDER_CASES:
        dx_m = CYLINDER_RADIUS_M / cells
        mesh = t0.cylinder(CYLINDER_RADIUS_M, 2 * dx_m).mesh
        domain = generate_material_domain(
            [DomainBody("cylinder", MaterialCategory.CASTING, "fictitious_alloy", mesh)],
            generate_voxel_grid(mesh, dx_m).grid,
            sand_thickness_m=((SAND_M, SAND_M), (SAND_M, SAND_M), (0.0, 0.0)),
            sand_material="fictitious_sand",
        )
        plain = _ring_deviations(replace(domain, contact_area=None), cells)
        corrected = _ring_deviations(domain, cells)
        for number, before in plain.items():
            after = corrected[number]
            if before.size:
                lines.append(
                    f"| {cells} | {number or 'deeper'} | {before.size} | "
                    f"{before.min():+.0%} -> {after.min():+.0%} | "
                    f"{before.max():+.0%} -> {after.max():+.0%} | "
                    f"{before.std():.1%} -> {after.std():.1%} |"
                )
    return lines


def main(arguments: list[str] | None = None) -> int:
    """Print the tables as Markdown."""
    parts = {"flat": flat, "cylinder": cylinder}
    parser = argparse.ArgumentParser(description="Measure the accuracy of the Niyama value.")
    parser.add_argument("part", nargs="?", choices=[*parts, "all"], default="all")
    wanted = parser.parse_args(arguments).part
    for name, part in parts.items():
        if wanted in (name, "all"):
            print(f"## {name}\n")
            print("\n".join(part()), flush=True)
            print()
    return 0


if __name__ == "__main__":
    sys.exit(main())
