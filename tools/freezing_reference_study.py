"""Compare the solidification solver with an exact solution of freezing.

Usage::

    uv run python tools/freezing_reference_study.py            # all, about three minutes
    uv run python tools/freezing_reference_study.py orders     # or table, contact, zone, niyama

The solution and its derivation: ``docs/theory/freezing-reference.md``. The results are in
``docs/measurements/freezing-reference.md``. All materials are fictitious.

``orders`` gives the errors of the local times by depth, for enthalpy curves of straight lines.
``table`` does it for a smooth curve, with more and fewer points in its table. ``contact`` freezes
metal against sand. ``zone`` gives the error of the local solidification time by the width of the
freezing zone in cells. ``niyama`` gives the error of the Niyama value by the place of its
evaluation point.

The error at a depth of x depends on x over the cell width alone, so one long run stands for all
grids: twice the depth is half the cell width.
"""

from __future__ import annotations

import argparse
import math
import sys
from collections.abc import Sequence
from itertools import pairwise
from pathlib import Path
from typing import Any

import numpy as np
from numpy.typing import NDArray
from scipy.integrate import cumulative_simpson
from scipy.optimize import brentq
from scipy.special import erf, erfc, erfcx

from mrfoundry.core.materials import Layer, Material, ResolvedEntry, ResolvedMaterial
from mrfoundry.mesh import MaterialCategory, MaterialDomain, MaterialEntry, MaterialTable
from mrfoundry.solid import (
    Adiabatic,
    EvaluationTemperature,
    InstantFill,
    NativeUpdateStep,
    Niyama,
    OuterCondition,
    OuterConditions,
    PrescribedTemperature,
    RunSettings,
    Side,
    SolidificationResult,
    simulate_solidification,
)

type Array = NDArray[np.float64]

# Fictitious materials: every number here is made up.
DENSITY_KG_PER_M3 = 1000.0
CAPACITY_J_PER_M3_K = 1e5
CONDUCTIVITY_W_PER_M_K = 30.0
SAND_CONDUCTIVITY_W_PER_M_K = 8.0
SOLIDUS_K, FACE_K, MOLD_K = 900.0, 300.0, 300.0
START_K, START_ON_SAND_K = 1050.0, 1000.0
LATENT_J_PER_M3 = 3e7
LOW_K, HIGH_K = 200.0, 1300.0
PERFECT_CONTACT_W_PER_M2_K = 1e12

SPACING_M = 1e-3
TABLE_POINTS = 1501
DEPTHS = (5, 10, 20, 40, 80, 160)
"""Depths in cells between which the errors are summed up. The first five cells are left out: the
heat flow through the face is infinite at the start, and they carry an error of their own."""


class Straight:
    """An alloy whose H(T) is made of straight lines, and its exact profile in closed form.

    ``face_k`` is the temperature of the cold face; without it the metal touches sand, and
    ``face_k`` is the temperature of the contact (equation 7).
    """

    def __init__(self, range_k: float, *, start_k: float, face_k: float | None) -> None:
        self.solidus_k, self.liquidus_k = SOLIDUS_K, SOLIDUS_K + range_k
        self.start_k, self.face_k = start_k, FACE_K
        slope = CAPACITY_J_PER_M3_K + LATENT_J_PER_M3 / range_k
        self._outside = math.sqrt(4.0 * CONDUCTIVITY_W_PER_M_K / CAPACITY_J_PER_M3_K)
        self._inside = math.sqrt(4.0 * CONDUCTIVITY_W_PER_M_K / slope)
        if face_k is not None:
            self._solve(face_k)
            return
        sand_j = math.sqrt(math.pi / (SAND_CONDUCTIVITY_W_PER_M_K * CAPACITY_J_PER_M3_K))

        def surplus(contact_k: float) -> float:
            self._solve(contact_k)
            flux = CONDUCTIVITY_W_PER_M_K * self._face_slope
            return float(flux - (contact_k - MOLD_K) / sand_j)

        self._solve(brentq(surplus, MOLD_K + 1.0, SOLIDUS_K - 1e-3, xtol=1e-12, rtol=1e-15))

    def _solve(self, face_k: float) -> None:
        """Find where solidus and liquidus lie, so that the metal starts at ``start_k``."""
        self.face_k = face_k

        def missing_k(solidus_eta: float) -> float:
            self._from_the_face(solidus_eta)
            if self.liquidus_eta == math.inf:
                return self.liquidus_k - self.start_k  # it never becomes liquid: too cold
            return float(self.at_k(np.array([20.0 * self._outside]))[0]) - self.start_k

        low, high = 1e-13 * self._outside, 5.0 * self._outside
        self._from_the_face(brentq(missing_k, low, high, xtol=1e-18, rtol=1e-15))

    def _from_the_face(self, solidus_eta: float) -> None:
        half = math.sqrt(math.pi) / 2.0
        self.solidus_eta = solidus_eta
        solid = self._outside * half * erf(solidus_eta / self._outside)
        self._face_slope = (self.solidus_k - self.face_k) / solid
        self._solidus_slope = self._face_slope * math.exp(-((solidus_eta / self._outside) ** 2))
        self.liquidus_eta = math.inf

        def below_liquidus_k(eta: float) -> float:
            return float(self._in_the_zone_k(np.array([eta]))[0]) - self.liquidus_k

        far = solidus_eta + 40.0 * self._inside
        if below_liquidus_k(far) > 0.0:
            self.liquidus_eta = brentq(below_liquidus_k, solidus_eta, far, xtol=1e-18, rtol=1e-15)
        self._liquidus_slope = self._solidus_slope * math.exp(
            (solidus_eta**2 - min(self.liquidus_eta, far) ** 2) / self._inside**2
        )

    def _piece_k(self, eta: Array, start: float, slope: float, width: float) -> Array:
        """The rise from ``start`` on, where T' = slope * exp((start^2 - eta^2) / width^2)."""
        damping = np.exp((start**2 - eta**2) / width**2)
        rise = erfcx(start / width) - damping * erfcx(eta / width)
        return np.asarray(slope * width * math.sqrt(math.pi) / 2.0 * rise, dtype=np.float64)

    def _in_the_zone_k(self, eta: Array) -> Array:
        return self.solidus_k + self._piece_k(
            eta, self.solidus_eta, self._solidus_slope, self._inside
        )

    def at_k(self, eta: Array) -> Array:
        """The exact temperature."""
        solid = self.face_k + self._piece_k(eta, 0.0, self._face_slope, self._outside)
        zone = self._in_the_zone_k(np.maximum(eta, self.solidus_eta))
        beyond = np.maximum(eta, self.liquidus_eta)
        liquid = self.liquidus_k + self._piece_k(
            beyond, self.liquidus_eta, self._liquidus_slope, self._outside
        )
        return np.where(
            eta < self.solidus_eta, solid, np.where(eta < self.liquidus_eta, zone, liquid)
        )

    def niyama(self, at_k: float) -> float:
        """G / sqrt(R) where the metal cools through ``at_k`` in the freezing range."""

        def above_k(eta: float) -> float:
            return float(self._in_the_zone_k(np.array([eta]))[0]) - at_k

        eta = self.solidus_eta
        if at_k > self.solidus_k:
            eta = brentq(above_k, eta, self.liquidus_eta + self._inside, xtol=1e-18, rtol=1e-15)
        damping = math.exp((self.solidus_eta**2 - eta**2) / self._inside**2)
        return math.sqrt(2.0 * self._solidus_slope * damping / eta)

    def alloy(self) -> ResolvedMaterial:
        points_k = (LOW_K, self.solidus_k, self.liquidus_k, HIGH_K)
        return _material(
            "fictitious_alloy",
            _scalar("density_solid_kg_per_m3", "kg/m3", DENSITY_KG_PER_M3, at_temperature_k=300.0),
            _scalar("latent_heat_j_per_kg", "J/kg", LATENT_J_PER_M3 / DENSITY_KG_PER_M3),
            _table("solid_fraction", "1", points_k, (1.0, 1.0, 0.0, 0.0), basis="mass"),
            *_constant(CONDUCTIVITY_W_PER_M_K),
            kind="alloy",
            family="cast_steel",
            thermal_model="cp_latent",
        )


class Smooth:
    """An alloy with a smooth H(T) and k(T), and its exact profile by numerical integration."""

    solidus_eta, liquidus_eta = 0.012, 0.030

    def __init__(self, table_points: int = TABLE_POINTS) -> None:
        self.face_k, self.start_k, self._points = FACE_K, START_K, table_points
        width = math.sqrt(4.0 * CONDUCTIVITY_W_PER_M_K / CAPACITY_J_PER_M3_K)
        eta = self._eta = np.linspace(0.0, 14.0 * width, 400_001)
        middle = 0.5 * (self.solidus_eta + self.liquidus_eta)
        place = (eta - middle) / (self.liquidus_eta - middle)
        bump = np.maximum(1.0 - place**2, 0.0) ** 4
        capacity = CAPACITY_J_PER_M3_K * (1.0 + 6.0 * bump)
        self._k = CONDUCTIVITY_W_PER_M_K * (1.0 + 0.3 * np.exp(-((eta / width) ** 2)))
        exponent = cumulative_simpson(eta * capacity / (2.0 * self._k), x=eta, initial=0.0)
        shape = np.exp(-exponent) / self._k
        j = cumulative_simpson(shape, x=eta, initial=0.0)
        flux = (self.start_k - self.face_k) / j[-1]
        self._at_k = self.face_k + flux * j
        self._enthalpy = cumulative_simpson(capacity * flux * shape, x=eta, initial=0.0)
        self.solidus_k, self.liquidus_k = (
            float(self.at_k(np.array(e))) for e in (self.solidus_eta, self.liquidus_eta)
        )

    def at_k(self, eta: Array) -> Array:
        """The exact temperature."""
        return np.asarray(np.interp(eta, self._eta, self._at_k), dtype=np.float64)

    def alloy(self) -> ResolvedMaterial:
        inner_k = np.linspace(self.face_k, self.start_k, self._points)
        eta = np.interp(inner_k, self._at_k, self._eta)
        k = np.interp(eta, self._eta, self._k)
        points_k = np.concatenate([[LOW_K], inner_k, [HIGH_K]])
        below = CAPACITY_J_PER_M3_K * (self.face_k - LOW_K)
        inner = below + np.interp(eta, self._eta, self._enthalpy)
        above = inner[-1] + CAPACITY_J_PER_M3_K * (HIGH_K - self.start_k)
        enthalpy = np.concatenate([[0.0], inner, [above]]) / DENSITY_KG_PER_M3
        conductivity = np.concatenate([k[:1], k, k[-1:]])
        return _material(
            "fictitious_alloy",
            _scalar("density_solid_kg_per_m3", "kg/m3", DENSITY_KG_PER_M3, at_temperature_k=300.0),
            _scalar("liquidus_temperature_k", "K", self.liquidus_k),
            _scalar("solidus_temperature_k", "K", self.solidus_k),
            _table("enthalpy_j_per_kg", "J/kg", points_k.tolist(), enthalpy.tolist()),
            _table(
                "thermal_conductivity_w_per_m_k",
                "W/(m*K)",
                points_k.tolist(),
                conductivity.tolist(),
            ),
            kind="alloy",
            family="cast_steel",
            thermal_model="enthalpy",
            reference_temperature_k=LOW_K,
        )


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


def _table(
    prop: str, unit: str, points_k: Sequence[float], values: Sequence[float], **extra: Any
) -> dict[str, Any]:
    return _entry(prop, unit, temperature_k=list(points_k), values=list(values), **extra)


def _constant(conductivity_w_per_m_k: float) -> list[dict[str, Any]]:
    c_p, k = CAPACITY_J_PER_M3_K / DENSITY_KG_PER_M3, conductivity_w_per_m_k
    return [
        _table("specific_heat_j_per_kg_k", "J/(kg*K)", (LOW_K, HIGH_K), (c_p, c_p)),
        _table("thermal_conductivity_w_per_m_k", "W/(m*K)", (LOW_K, HIGH_K), (k, k)),
    ]


def _material(name: str, *entries: dict[str, Any], **fields: Any) -> ResolvedMaterial:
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


def _cells_reached(conductivity_w_per_m_k: float, time_s: float) -> int:
    """So many cells that the last one has not changed yet."""
    diffusivity = conductivity_w_per_m_k / CAPACITY_J_PER_M3_K
    return math.ceil(5.2 * math.sqrt(4.0 * diffusivity * time_s) / SPACING_M)


def run(
    case: Straight | Smooth,
    front: int,
    *,
    on_sand: bool = False,
    output_fronts: Sequence[float] = (),
    observers: Sequence[Niyama] = (),
) -> SolidificationResult:
    """Freeze the metal until the solidus is ``front`` cells deep.

    ``output_fronts`` are depths of the solidus in cells at which the fields are stored as well.
    """
    time_s = (front * SPACING_M / case.solidus_eta) ** 2
    # The conductivity of the smooth case is up to 1.3 times higher.
    metal = _cells_reached(1.3 * CONDUCTIVITY_W_PER_M_K, time_s)
    sand = _cells_reached(SAND_CONDUCTIVITY_W_PER_M_K, time_s) if on_sand else 0
    table = MaterialTable(
        (
            MaterialEntry(1, "fictitious_alloy", MaterialCategory.CASTING),
            MaterialEntry(2, "fictitious_sand", MaterialCategory.SAND),
        )
    )
    ids = np.array([2] * sand + [1] * metal, dtype=np.uint8)[:, None, None]
    materials = [case.alloy()]
    sides: dict[Side, OuterCondition] = {side: Adiabatic() for side in Side}
    if on_sand:
        materials += [
            _material(
                "fictitious_sand",
                _scalar(
                    "density_solid_kg_per_m3", "kg/m3", DENSITY_KG_PER_M3, at_temperature_k=300.0
                ),
                *_constant(SAND_CONDUCTIVITY_W_PER_M_K),
                kind="mold",
            ),
            _material(
                "fictitious_contact",
                _scalar(
                    "heat_transfer_coefficient_w_per_m2_k",
                    "W/(m2*K)",
                    PERFECT_CONTACT_W_PER_M2_K,
                ),
                kind="interface",
                alloy_id="fictitious_alloy",
                mold_id="fictitious_sand",
            ),
        ]
    else:
        sides[Side.X_MIN] = PrescribedTemperature(case.face_k)
    return simulate_solidification(
        MaterialDomain(ids, (0.0, 0.0, 0.0), (SPACING_M,) * 3, table),
        {material.id: material for material in materials},
        initial=InstantFill(case.start_k, MOLD_K),
        settings=RunSettings(
            end_time_s=time_s,
            output_times_s=[time_s * (depth / front) ** 2 for depth in output_fronts],
        ),
        outer=OuterConditions(sides),
        observers=observers,
        update_step=NativeUpdateStep,
    )


class Errors:
    """Relative errors of the local times of one run, by the depth of the cell."""

    def __init__(self, case: Straight | Smooth, result: SolidificationResult, sand: int = 0):
        solidus_s = result.solidification_time_s[sand:, 0, 0]
        liquidus_s = result.liquidus_time_s[sand:, 0, 0]
        self.depth_cells = np.arange(solidus_s.size) + 0.5
        square = (self.depth_cells * SPACING_M) ** 2
        exact = square / case.solidus_eta**2, square / case.liquidus_eta**2
        self.of = {
            "solidus time": solidus_s / exact[0] - 1.0,
            "liquidus time": liquidus_s / exact[1] - 1.0,
            "local solidification time": (solidus_s - liquidus_s) / (exact[0] - exact[1]) - 1.0,
        }

    def rows(self, name: str, front: int) -> list[str]:
        """Root mean square between the depths, its sign, and the order from one to the next."""
        pairs = [(low, high) for low, high in pairwise(DEPTHS) if high <= front]
        rows = []
        for quantity, error in self.of.items():
            parts = [error[low:high] for low, high in pairs]
            size = [float(np.sqrt(np.mean(part**2))) for part in parts]
            orders = [math.log2(a / b) for a, b in pairwise(size)]
            cells = [
                f"{math.copysign(100.0 * s, float(np.mean(p))):+.2g}"
                for s, p in zip(size, parts, strict=True)
            ]
            order = " ".join(f"{value:.2f}" for value in orders)
            rows.append(f"| {name} | {quantity} | {' | '.join(cells)} | {order} |")
        return rows


def _header(front: int) -> list[str]:
    columns = [f"{low} to {high}" for low, high in pairwise(DEPTHS) if high <= front]
    return [
        f"| case | error (%) of the | {' | '.join(columns)} | order |",
        "|" + "---|" * (len(columns) + 3),
    ]


def orders() -> list[str]:
    front = DEPTHS[-1]
    lines = _header(front)
    for range_k in (100.0, 10.0, 1.0):
        case = Straight(range_k, start_k=START_K, face_k=FACE_K)
        lines += Errors(case, run(case, front)).rows(f"{range_k:g} K", front)
    return lines


def table() -> list[str]:
    lines = _header(80)
    for points in (TABLE_POINTS, 151, 41):
        case = Smooth(points)
        lines += Errors(case, run(case, 80)).rows(f"{points} points", 80)
    return lines


def contact() -> list[str]:
    lines = [
        "| range (K) | cells | contact (K) | its largest error (K) | largest error in sand (K) |",
        "|---|---|---|---|---|",
    ]
    for range_k in (40.0, 1.0):
        case = Straight(range_k, start_k=START_ON_SAND_K, face_k=None)
        for front in (20, 40, 80):
            # The contact temperature swings once while the front crosses a cell.
            passing = [front - 1.0 + part / 20.0 for part in range(20)]
            result = run(case, front, on_sand=True, output_fronts=passing)
            sand = int(np.count_nonzero(result.domain.material_ids == 2))
            fields_k = np.stack([output.temperature_k[:, 0, 0] for output in result.outputs])
            at_k = fields_k[-1]
            # The same heat flows through the two half cells at the contact.
            k_sand, k_metal = SAND_CONDUCTIVITY_W_PER_M_K, CONDUCTIVITY_W_PER_M_K
            seen_k = (k_sand * fields_k[:, sand - 1] + k_metal * fields_k[:, sand]) / (
                k_sand + k_metal
            )
            off_k = float(np.max(np.abs(seen_k - case.face_k)))
            depth_m = (np.arange(sand)[::-1] + 0.5) * SPACING_M
            width_m = math.sqrt(4.0 * k_sand / CAPACITY_J_PER_M3_K * result.end_time_s)
            exact_k = MOLD_K + (case.face_k - MOLD_K) * erfc(depth_m / width_m)
            worst_k = float(np.max(np.abs(at_k[:sand] - exact_k)))
            lines.append(
                f"| {range_k:g} | {front} | {case.face_k:.4f} | {off_k:.2g} | {worst_k:.2g} |"
            )
    return lines


def zone() -> list[str]:
    """All cells at least five deep of seven ranges, by the width of their freezing zone."""
    widths, found = [], []
    for range_k in (1.0, 3.0, 10.0, 20.0, 40.0, 70.0, 100.0):
        case = Straight(range_k, start_k=START_K, face_k=FACE_K)
        errors = Errors(case, run(case, 80))
        depth = errors.depth_cells[5:80]
        widths.append(depth * (case.liquidus_eta - case.solidus_eta) / case.solidus_eta)
        found.append(errors.of["local solidification time"][5:80])
    width, error = np.concatenate(widths), 100.0 * np.concatenate(found)
    lines = [
        "| zone (cells) | cells | lowest error (%) | median | highest |",
        "|---|---|---|---|---|",
    ]
    for low, high in pairwise((0.0, 0.1, 0.25, 0.5, 1.0, 2.0, 4.0, 8.0, 16.0, 40.0)):
        part = error[(width >= low) & (width < high)]
        if part.size:
            lines.append(
                f"| {low:g} to {high:g} | {part.size} | {part.min():+.3g} | {np.median(part):+.3g} "
                f"| {part.max():+.3g} |"
            )
    return lines


def niyama() -> list[str]:
    """Errors of the Niyama value by the place of the evaluation point in the freezing range."""
    lines = [
        "| range (K) | point | exact | 10 to 20 | 20 to 40 | 40 to 80 |",
        "|---|---|---|---|---|---|",
    ]
    for range_k in (10.0, 30.0, 100.0):
        case = Straight(range_k, start_k=START_K, face_k=FACE_K)
        for share in (0.0, 0.1, 0.5, 0.9):
            at_k = case.solidus_k + share * range_k
            observer = Niyama(EvaluationTemperature(at_k, source="TODO(source)"))
            run(case, 85, observers=(observer,))
            exact = case.niyama(at_k)
            values = observer.result.niyama_sqrt_k_sqrt_s_per_m[:, 0, 0]
            error = 100.0 * (values / exact - 1.0)
            parts = [error[low:high] for low, high in ((10, 20), (20, 40), (40, 80))]
            cells = [f"{np.median(p):+.2g} ({p.min():+.2g} to {p.max():+.2g})" for p in parts]
            lines.append(f"| {range_k:g} | {share:.0%} | {exact:.0f} | {' | '.join(cells)} |")
    return lines


PARTS = {"orders": orders, "table": table, "contact": contact, "zone": zone, "niyama": niyama}


def main(arguments: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.partition("\n")[0])
    parser.add_argument("part", nargs="?", choices=PARTS, help="only this part")
    part = parser.parse_args(arguments).part
    for name in [part] if part else PARTS:
        print(f"\n{name}\n")
        print("\n".join(PARTS[name]()), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
